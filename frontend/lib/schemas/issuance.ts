/** Issuing invoices through ARCA (/api/issuance), validated at the boundary. */
import { z } from "zod";
import { invoiceTypeSchema } from "@/lib/schemas/templates";

/** What issuing would do to the Monotributo figures. Amounts are decimal strings in pesos. */
export const issueCheckSchema = z.object({
  /** False: no category table loaded, so nothing was compared. */
  judged: z.boolean(),
  limit_k: z.string().nullable(),
  total_before: z.string(),
  total_after: z.string(),
  percent_before: z.string().nullable(),
  percent_after: z.string().nullable(),
  level_after: z.enum(["safe", "warning", "danger"]).nullable(),
  /** Issuing needs the user's explicit acknowledgement. */
  exceeds_k: z.boolean(),
  category_before: z.string().nullable(),
  category_after: z.string().nullable(),
  /** Once issued: pesos left before K (negative: over) and before the projection moves up. */
  left_to_k: z.string().nullable(),
  category_left: z.string().nullable(),
  /** The recategorization total on the category table, without and with the invoice (null: nothing to compare). */
  ladder: z
    .object({
      /** A to K, each with its annual limit. */
      steps: z.array(z.object({ letter: z.string(), limit: z.string() })).min(1),
      total_before: z.string(),
      total_after: z.string(),
      annualized: z.boolean(),
    })
    .nullable(),
});

export const issuePreviewSchema = z.object({
  template_id: z.string(),
  invoice_type: invoiceTypeSchema,
  point_of_sale: z.number().int(),
  number: z.number().int(),
  number_text: z.string(),
  issue_date: z.string(),
  currency: z.enum(["USD", "ARS"]),
  total: z.string(),
  /** ARCA's rate (pesos per dollar); "1" for pesos. */
  rate: z.string(),
  rate_date: z.string().nullable(),
  total_ars: z.string(),
  service_from: z.string(),
  service_to: z.string(),
  payment_due: z.string(),
  client_name: z.string(),
  client_id_label: z.string(),
  client_id: z.string().nullable(),
  client_iva_condition: z.string().nullable(),
  client_country: z.string().nullable(),
  payment_method: z.string().nullable(),
  description: z.string(),
  issuer_name: z.string().nullable(),
  issuer_address: z.string().nullable(),
  is_test: z.boolean(),
  check: issueCheckSchema,
  /** Issuer data Ajustes still lacks (Spanish labels). */
  missing_issuer_fields: z.array(z.string()),
  /** Id of the unresolved issuance that holds this sequence, if any. */
  blocked_by: z.string().nullable(),
});

export const issuanceStateSchema = z.enum(["pending", "authorized", "rejected", "unknown", "not_issued", "conflict"]);

const comparedFieldsSchema = z.record(z.string(), z.string());

export const issuanceSchema = z.object({
  id: z.string(),
  environment: z.string(),
  invoice_type: invoiceTypeSchema,
  point_of_sale: z.number().int(),
  number: z.number().int(),
  number_text: z.string(),
  template_id: z.string().nullable(),
  state: issuanceStateSchema,
  unresolved: z.boolean(),
  /** Authorized by ARCA, but its PDF and invoice still need "Completar". */
  pdf_missing: z.boolean(),
  issue_date: z.string(),
  client_name: z.string(),
  currency: z.enum(["USD", "ARS"]),
  total: z.string(),
  rate: z.string(),
  total_ars: z.string(),
  cae: z.string().nullable(),
  cae_due_date: z.string().nullable(),
  error_code: z.string().nullable(),
  error_message: z.string().nullable(),
  observations: z.array(z.object({ code: z.coerce.string(), message: z.string() })),
  resolution_note: z.string().nullable(),
  invoice_id: z.string().nullable(),
  created_at: z.string(),
  sent_at: z.string().nullable(),
  resolved_at: z.string().nullable(),
  /** Unresolved only: from when "Consultar a ARCA" is accepted (UTC). */
  resolve_after: z.string().nullable(),
  conflict: z
    .object({
      asked_at: z.string(),
      last_number: z.number().int(),
      sent: comparedFieldsSchema,
      /** Null: ARCA used the number but has no invoice under it. */
      found: comparedFieldsSchema.nullable(),
    })
    .nullable(),
  /** Authorized only: the last time ARCA showed the invoice back. Null: never asked. */
  verification: z
    .object({
      outcome: z.enum(["verified", "mismatch", "failed"]),
      checked_at: z.string(),
      /** False with "mismatch": ARCA has no invoice under that number. */
      found: z.boolean(),
      differences: z.array(z.object({ field: z.string(), sent: z.string(), found: z.string() })),
      /** A later attempt ARCA didn't answer: the outcome above still stands. */
      retry_failed_at: z.string().nullable(),
    })
    .nullable(),
});

export const issuanceListSchema = z.array(issuanceSchema);

export type IssueCheck = z.infer<typeof issueCheckSchema>;
export type IssuePreview = z.infer<typeof issuePreviewSchema>;
export type Issuance = z.infer<typeof issuanceSchema>;
export type IssuanceState = z.infer<typeof issuanceStateSchema>;

/** The backend's minimum for the note that dismisses a conflict. */
export const MIN_NOTE_LENGTH = 10;

const AMOUNT = /^\d{1,10}([.,]\d{1,2})?$/;

/** An amount as typed ("3000", "3.000,50" is not accepted: no thousands marks) → "3000.50", or null. */
export function parseAmount(typed: string): string | null {
  const value = typed.trim();
  if (!AMOUNT.test(value)) return null;
  const amount = value.replace(",", ".");
  return Number(amount) > 0 ? amount : null;
}

export function isTest(environment: string): boolean {
  return environment === "homologacion";
}
