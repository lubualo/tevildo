/**
 * Reference dollar rate (GET /api/fx/usd), validated at the boundary.
 * Display only: US$ figures are ARS ÷ this rate (see backend
 * services/fx_reference.py); nothing fiscal depends on it.
 */
import { z } from "zod";

export const usdReferenceSchema = z.object({
  kind: z.string(),
  rate: z.string().regex(/^\d+(\.\d+)?$/),
  source: z.string(),
  quote_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  quoted_at: z.string(),
  fetched_at: z.string(),
  stale: z.boolean(),
});

export type UsdReference = z.infer<typeof usdReferenceSchema>;
