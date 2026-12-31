import { z } from "zod";

// Form uses strings (HTML inputs), we convert to proper types when submitting
export const invoiceFormSchema = z.object({
  issue_date: z.string().optional(),
  invoice_type: z.string().optional(),
  invoice_number: z.string().optional(),
  client_name: z.string().optional(),
  client_tax_id: z.string().optional(),
  currency: z.string().optional(),
  total_ars: z.string().optional(),
  total_original: z.string().optional(),
  fx_rate: z.string().optional(),
  fx_date: z.string().optional(),
  fx_source: z.string().optional(),
  notes: z.string().optional(),
  document_kind: z.string().optional(),
  // "" while a credit note isn't linked to the invoice it cancels
  cancels_invoice_id: z.string().optional(),
});

export type InvoiceFormData = z.infer<typeof invoiceFormSchema>;

export const INVOICE = "invoice";
export const CREDIT_NOTE = "credit_note";

/** The other document of a cancellation, as far as a link needs it. */
export interface LinkedDocument {
  id: string;
  invoice_type: string | null;
  invoice_number: string | null;
  issue_date: string | null;
  locked_at: string | null;
}

// API response types
export interface Invoice {
  id: string;
  status: string;
  uploaded_at: string;
  issue_date: string | null;
  invoice_type: string | null;
  invoice_number: string | null;
  client_name: string | null;
  client_tax_id: string | null;
  currency: string | null;
  total_ars: number | null;
  total_original: number | null;
  fx_rate: number | null;
  fx_date: string | null;
  fx_source: string | null;
  notes: string | null;
  locked_at: string | null;
  // Fields still required before locking (rule lives in the backend)
  missing_lock_fields: string[];
  point_of_sale: string | null;
  // Issued through ARCA by the app: "homologacion" (a test invoice) or "produccion"
  arca_environment: string | null;
  issuance: { id: string; cae: string | null; cae_due_date: string | null } | null;
  // "invoice" or "credit_note" (a nota de crédito, which cancels one invoice in full)
  document_kind: string;
  cancels_invoice_id: string | null;
  // Credit note: the invoice it cancels. Invoice: the credit note that cancels it
  cancels: LinkedDocument | null;
  cancelled_by: LinkedDocument | null;
}

export function isCreditNote(invoice: Pick<Invoice, "document_kind">): boolean {
  return invoice.document_kind === CREDIT_NOTE;
}

/** Cancelled for good: its credit note is locked, so it no longer counts with it. */
export function isCancelled(invoice: Pick<Invoice, "cancelled_by">): boolean {
  return Boolean(invoice.cancelled_by?.locked_at);
}

export function documentName(invoice: Pick<Invoice, "document_kind">): string {
  return isCreditNote(invoice) ? "Nota de crédito" : "Factura";
}

export interface ParsedDataAttempt {
  id: string;
  created_at: string;
  parser_name: string;
  confidence: number;
  warnings: string | null;
  extracted_data: {
    invoice_type?: string;
    invoice_number?: string;
    issue_date?: string;
    client_name?: string;
    client_tax_id?: string;
    currency?: string;
    total_original?: number;
    total_ars?: number;
    fx_rate?: number;
    fx_date?: string;
    fx_source?: string;
    cae?: string;
    notes?: string;
    document_kind?: string;
    // Credit notes: the number of the invoice the PDF says it cancels
    cancels_number?: string | null;
  };
}

// Labels for the backend's lock-rule field names (display only)
export const LOCK_FIELD_LABELS: Record<string, string> = {
  issue_date: "fecha de emisión",
  invoice_type: "tipo",
  invoice_number: "número",
  currency: "moneda",
  total_original: "total en moneda original",
  fx_rate: "tipo de cambio",
  total_ars: "total en pesos",
  cancels_invoice_id: "factura que anula",
};

/** Form values exactly as the saved invoice would populate them. */
export function formFromInvoice(invoice: Invoice): InvoiceFormData {
  return {
    issue_date: invoice.issue_date || "",
    invoice_type: invoice.invoice_type || "",
    invoice_number: invoice.invoice_number || "",
    client_name: invoice.client_name || "",
    client_tax_id: invoice.client_tax_id || "",
    currency: invoice.currency || "",
    total_ars: invoice.total_ars?.toString() || "",
    total_original: invoice.total_original?.toString() || "",
    fx_rate: invoice.fx_rate?.toString() || "",
    fx_source: invoice.fx_source || "",
    notes: invoice.notes || "",
    document_kind: invoice.document_kind || INVOICE,
    cancels_invoice_id: invoice.cancels_invoice_id || "",
  };
}

const NUMERIC_FIELDS: ReadonlySet<keyof InvoiceFormData> = new Set(["total_ars", "total_original", "fx_rate"]);

function sameValue(key: keyof InvoiceFormData, current: string, saved: string): boolean {
  if (NUMERIC_FIELDS.has(key) && current !== "" && saved !== "") {
    // "100.50" in the form equals 100.5 saved
    return Number(current) === Number(saved);
  }
  return current === saved;
}

/** True when the form shows values that are not what is saved (lock uses the saved ones). */
export function hasUnsavedChanges(values: InvoiceFormData, invoice: Invoice): boolean {
  const saved = formFromInvoice(invoice);
  return (Object.keys(saved) as (keyof InvoiceFormData)[]).some(
    (key) => !sameValue(key, (values[key] ?? "").trim(), (saved[key] ?? "").trim()),
  );
}
