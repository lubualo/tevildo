/** ARCA's answers (/api/arca/*), validated at the boundary. */
import { z } from "zod";

/** Can the server reach ARCA? (POST /api/arca/check) */
export const arcaCheckSchema = z.object({
  checked_at: z.string(),
  checks: z.array(
    z.object({
      environment: z.enum(["homologacion", "produccion"]),
      service: z.enum(["wsaa", "wsfe", "wsfex"]),
      health: z.enum(["ok", "degraded", "unreachable"]),
      problem: z.string().nullable(),
      duration_ms: z.number(),
    }),
  ),
});

export type ArcaCheck = z.infer<typeof arcaCheckSchema>;
export type ArcaServiceCheck = ArcaCheck["checks"][number];

/** Is there a certificate to log in with, and until when? (GET /api/arca/credentials) */
export const arcaCredentialsSchema = z.object({
  state: z.enum(["missing", "invalid", "expired", "ready"]),
  expires_at: z.string().nullable(),
});

export type ArcaCredentials = z.infer<typeof arcaCredentialsSchema>;

/** The last numbers ARCA authorized (POST /api/arca/last-numbers). */
export const arcaLastNumbersSchema = z.object({
  point_of_sale: z.number().int(),
  results: z.array(
    z.object({
      invoice_type: z.enum(["E", "C"]),
      /** 0: none authorized yet. Null: see `problem`. */
      number: z.number().int().nullable(),
      problem: z.string().nullable(),
    }),
  ),
});

export type ArcaLastNumbers = z.infer<typeof arcaLastNumbersSchema>;

/** The highest punto de venta ARCA's services accept (the API enforces it too). */
const MAX_POINT_OF_SALE = 99998;

/** What the user types: digits, leading zeros allowed ("2" or "00002"). */
export const pointOfSaleSchema = z
  .string()
  .trim()
  .regex(/^\d{1,5}$/)
  .transform(Number)
  .refine((value) => value >= 1 && value <= MAX_POINT_OF_SALE);
