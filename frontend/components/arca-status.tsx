"use client";

import { useEffect, useState } from "react";
import { Check, Loader2, TriangleAlert } from "lucide-react";
import { NETWORK_ERROR, apiErrorMessage, apiFetch } from "@/lib/api";
import { arcaLastNumbersSchema, type ArcaLastNumbers } from "@/lib/schemas/arca";

const CHECK_FAILED = "No se pudo saber si ARCA responde.";

type Status = { kind: "checking" } | { kind: "ok" } | { kind: "down"; problem: string };

/**
 * Asks for the last number of the sequence, the question issuing starts with.
 * ARCA's own health check isn't enough: it can say OK while this times out.
 */
async function requestStatus(invoiceType: string, pointOfSale: number): Promise<Status> {
  try {
    const response = await apiFetch("/api/arca/last-numbers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ point_of_sale: pointOfSale, invoice_type: invoiceType }),
    });
    if (!response.ok) return { kind: "down", problem: await apiErrorMessage(response, CHECK_FAILED) };
    const parsed = arcaLastNumbersSchema.safeParse(await response.json());
    const result = parsed.success ? parsed.data.results[0] : undefined;
    if (!result) return { kind: "down", problem: CHECK_FAILED };
    return result.number === null ? { kind: "down", problem: result.problem ?? CHECK_FAILED } : { kind: "ok" };
  } catch {
    return { kind: "down", problem: NETWORK_ERROR };
  }
}

/**
 * Whether ARCA is answering, before filling anything in. Reads only, and never
 * stops the preview. Give it a `key` per sequence: it asks once when it appears.
 */
export function ArcaStatus({
  invoiceType,
  pointOfSale,
}: {
  invoiceType: ArcaLastNumbers["results"][number]["invoice_type"];
  pointOfSale: number;
}) {
  const [status, setStatus] = useState<Status>({ kind: "checking" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let ignore = false;
    requestStatus(invoiceType, pointOfSale).then((next) => {
      if (!ignore) setStatus(next);
    });
    return () => {
      ignore = true;
    };
  }, [invoiceType, pointOfSale, attempt]);

  const retry = () => {
    setStatus({ kind: "checking" });
    setAttempt((current) => current + 1);
  };

  return (
    <div aria-live="polite" data-testid="arca-status" className="text-[13px] leading-snug">
      {status.kind === "checking" && (
        <p className="flex items-start gap-2 text-muted-foreground">
          <Loader2 className="mt-0.5 size-3.5 shrink-0 animate-spin" aria-hidden="true" />
          Viendo si ARCA de prueba responde…
        </p>
      )}
      {status.kind === "ok" && (
        <p className="flex items-start gap-2 text-muted-foreground">
          <Check className="mt-0.5 size-3.5 shrink-0 text-celeste" aria-hidden="true" />
          ARCA de prueba responde.
        </p>
      )}
      {status.kind === "down" && (
        <div className="flex items-start gap-2 rounded-md bg-status-warning-tint px-3 py-2.5 text-status-warning">
          <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <p>
            {status.problem} Es probable que la vista previa también falle.{" "}
            <button type="button" onClick={retry} className="font-medium underline underline-offset-4">
              Volver a probar
            </button>
          </p>
        </div>
      )}
    </div>
  );
}
