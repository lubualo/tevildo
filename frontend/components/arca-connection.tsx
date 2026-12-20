"use client";

import { useState } from "react";
import { Check, X } from "lucide-react";
import { ArcaLastNumbers } from "@/components/arca-last-numbers";
import { ErrorAlert } from "@/components/error-alert";
import { Panel } from "@/components/page";
import { Button } from "@/components/ui/button";
import { NETWORK_ERROR, apiErrorMessage, apiFetch } from "@/lib/api";
import { arcaCheckSchema, type ArcaCheck, type ArcaServiceCheck } from "@/lib/schemas/arca";

const CHECK_FAILED = "No se pudo probar la conexión con ARCA";

const ENVIRONMENTS: { key: ArcaServiceCheck["environment"]; title: string; description: string }[] = [
  { key: "homologacion", title: "ARCA de prueba", description: "Para practicar, sin facturas reales." },
  { key: "produccion", title: "ARCA real", description: "Donde se emiten las facturas de verdad." },
];

const SERVICE_LABELS: Record<ArcaServiceCheck["service"], string> = {
  wsaa: "Ingreso",
  wsfe: "Factura C",
  wsfex: "Factura E",
};

function summary(checks: ArcaServiceCheck[]): string {
  const failing = checks.filter((check) => check.health !== "ok").length;
  if (failing === 0) return "ARCA responde bien desde este servidor.";
  if (failing === checks.length) return "Ningún servicio de ARCA funciona desde este servidor.";
  const verb = failing === 1 ? "funciona" : "funcionan";
  return `${failing} de ${checks.length} servicios de ARCA no ${verb} desde este servidor.`;
}

function ServiceRow({ check }: { check: ArcaServiceCheck }) {
  const ok = check.health === "ok";
  return (
    <li className="flex items-start gap-3 py-2 text-sm">
      {ok ? (
        <Check className="mt-0.5 size-4 shrink-0 text-celeste" aria-hidden="true" />
      ) : (
        <X className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
      )}
      <span className="w-20 shrink-0 font-medium">{SERVICE_LABELS[check.service]}</span>
      <span className={ok ? "text-muted-foreground" : "text-destructive"}>{check.problem ?? "Responde"}</span>
    </li>
  );
}

/** Whether this server can reach ARCA's web services. Reads only: nothing is issued. */
export function ArcaConnection({ className }: { className?: string }) {
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState<ArcaCheck | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleCheck = async () => {
    setChecking(true);
    setError(null);
    setResult(null);
    try {
      const response = await apiFetch("/api/arca/check", { method: "POST" });
      if (!response.ok) {
        setError(await apiErrorMessage(response, CHECK_FAILED));
        return;
      }
      const parsed = arcaCheckSchema.safeParse(await response.json());
      if (parsed.success) setResult(parsed.data);
      else setError(CHECK_FAILED);
    } catch {
      setError(NETWORK_ERROR);
    } finally {
      setChecking(false);
    }
  };

  return (
    <Panel aria-labelledby="arca-title" className={className}>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
        <div>
          <h2 id="arca-title" className="text-base font-semibold">
            Conexión con ARCA
          </h2>
          <p className="text-sm text-muted-foreground">
            Comprobá si Tevildo puede comunicarse con ARCA. No se emite ninguna factura.
          </p>
        </div>
        <Button variant="outline" size="sm" disabled={checking} onClick={handleCheck} className="shrink-0">
          {checking ? "Probando…" : "Probar conexión"}
        </Button>
      </div>

      <div aria-live="polite" aria-busy={checking}>
        {checking && <p className="mt-4 text-sm text-muted-foreground">Consultando a ARCA. Puede tardar unos segundos.</p>}
        {result && (
          <div className="mt-4 border-t pt-4">
            <p className="text-sm font-medium">{summary(result.checks)}</p>
            <div className="mt-4 grid gap-6 sm:grid-cols-2">
              {ENVIRONMENTS.map(({ key, title, description }) => (
                <div key={key}>
                  <h3 className="text-sm font-medium">{title}</h3>
                  <p className="text-sm text-muted-foreground">{description}</p>
                  <ul className="mt-2 divide-y">
                    {result.checks
                      .filter((check) => check.environment === key)
                      .map((check) => (
                        <ServiceRow key={check.service} check={check} />
                      ))}
                  </ul>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
      {error && (
        <div className="mt-4">
          <ErrorAlert message={error} onRetry={handleCheck} />
        </div>
      )}

      <ArcaLastNumbers />
    </Panel>
  );
}
