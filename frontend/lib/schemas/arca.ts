/** Can the server reach ARCA? (POST /api/arca/check), validated at the boundary. */
import { z } from "zod";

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
