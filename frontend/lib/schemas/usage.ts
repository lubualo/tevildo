/**
 * Monotributo status (GET /api/monotributo/usage), validated at the boundary.
 *
 * Money arrives as exact decimal strings; it is only converted to a number
 * to format it for display, never summed here (the backend owns the math).
 */
import { z } from "zod";

const money = z.string().regex(/^-?\d+\.\d{2}$/);

const windowTotalsSchema = z.object({
  key: z.string(),
  title: z.string(),
  period: z.string(),
  from: z.string(),
  to: z.string(),
  locked_total_ars: money,
  locked_count: z.number().int(),
  pending_total_ars: money,
  pending_count: z.number().int(),
  pending_without_amount: z.number().int(),
  /** Invoices of the window that a locked credit note of the same window cancels: they don't count. */
  cancelled_count: z.number().int(),
});

const recategorizationSchema = z.object({
  window: z.string(),
  deadline: z.string(),
  applies: z.boolean(),
  reason: z.string().nullable(),
  months_active: z.number().int().nullable(),
  annualized: z.boolean(),
  computed_total_ars: money,
  table_name: z.string().nullable(),
  table_valid_from: z.string().nullable(),
  table_basis: z.enum(["today", "deadline"]),
  projected_category: z.string().nullable(),
  exceeds_max: z.boolean(),
  current_category: z.string().nullable(),
  current_limit_ars: money.nullable(),
  headroom_current_ars: money.nullable(),
  headroom_next_ars: money.nullable(),
});

export const usageSchema = z.object({
  today: z.string(),
  company_name: z.string().nullable(),
  income_type: z.enum(["services", "goods"]),
  current_category: z.string().nullable(),
  activity_start_date: z.string().nullable(),
  table: z.object({ name: z.string(), valid_from: z.string() }),
  windows: z.object({
    exclusion: windowTotalsSchema,
    current_recategorization: windowTotalsSchema,
    last_recategorization: windowTotalsSchema,
  }),
  exclusion: z.object({
    window: z.string(),
    table_name: z.string(),
    limit_k_ars: money,
    percentage: z.number(),
    with_pending_percentage: z.number(),
    status: z.enum(["safe", "warning", "danger"]),
    peak: z
      .object({
        issue_date: z.string(),
        invoice_number: z.string().nullable(),
        rolling_total_ars: money,
        limit_k_ars: money,
        percentage: z.number(),
        breached: z.boolean(),
      })
      .nullable(),
    unjudged: z.array(z.string()),
  }),
  recategorizations: z.object({
    current: recategorizationSchema,
    last: recategorizationSchema,
  }),
  categories: z.array(
    z.object({
      category_letter: z.string(),
      limit_ars: money,
      is_current: z.boolean(),
      is_projected: z.boolean(),
      fits: z.boolean().nullable(),
    }),
  ),
});

export type UsageResponse = z.infer<typeof usageSchema>;
export type WindowTotals = z.infer<typeof windowTotalsSchema>;
export type Recategorization = z.infer<typeof recategorizationSchema>;
export type ExclusionLevel = UsageResponse["exclusion"]["status"];
