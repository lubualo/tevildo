"use client";

import { useEffect, useState } from "react";
import { ErrorAlert } from "@/components/error-alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { NETWORK_ERROR, apiErrorMessage, apiFetch, loadJson } from "@/lib/api";
import { formatTimestampDate, formatInvoiceNumber } from "@/lib/format";
import {
  arcaCredentialsSchema,
  arcaLastNumbersSchema,
  pointOfSaleSchema,
  type ArcaCredentials,
  type ArcaLastNumbers as LastNumbers,
} from "@/lib/schemas/arca";

const STATUS_FAILED = "No se pudo saber si el certificado de ARCA está configurado";
const QUERY_FAILED = "No se pudieron consultar los números en ARCA";

const INVOICE_TYPE_LABELS: Record<LastNumbers["results"][number]["invoice_type"], string> = {
  E: "Factura E",
  C: "Factura C",
};

function CertificateStatus({ credentials }: { credentials: ArcaCredentials }) {
  const { state, expires_at: expiresAt } = credentials;
  if (state === "ready" && expiresAt) {
    return <p className="text-sm text-muted-foreground">Certificado válido hasta el {formatTimestampDate(expiresAt)}.</p>;
  }
  if (state === "expired" && expiresAt) {
    return (
      <p className="text-sm text-destructive">
        El certificado venció el {formatTimestampDate(expiresAt)}. Hay que crear uno nuevo.
      </p>
    );
  }
  if (state === "invalid") {
    return (
      <p className="text-sm text-destructive">
        El certificado configurado no se puede usar. Revisá las variables ARCA_ de este servidor.
      </p>
    );
  }
  return (
    <p className="text-sm text-muted-foreground">
      <span className="font-medium text-foreground">Sin configurar.</span> Este servidor no tiene un certificado para
      ingresar a ARCA.
    </p>
  );
}

function ResultRow({ pointOfSale, result }: { pointOfSale: number; result: LastNumbers["results"][number] }) {
  return (
    <li className="flex items-start gap-3 py-2 text-sm">
      <span className="w-20 shrink-0 font-medium">{INVOICE_TYPE_LABELS[result.invoice_type]}</span>
      {result.number === null ? (
        <span className="min-w-0 break-words text-destructive">{result.problem ?? QUERY_FAILED}</span>
      ) : result.number === 0 ? (
        <span className="text-muted-foreground">Todavía no hay ninguna</span>
      ) : (
        <span className="tabular-nums">{formatInvoiceNumber(pointOfSale, result.number)}</span>
      )}
    </li>
  );
}

/** The last invoice numbers in ARCA's test environment. Reads only: nothing is issued. */
export function ArcaLastNumbers() {
  const [credentials, setCredentials] = useState<ArcaCredentials | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  const [pointOfSale, setPointOfSale] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [querying, setQuerying] = useState(false);
  const [result, setResult] = useState<LastNumbers | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    loadJson<unknown>("/api/arca/credentials", STATUS_FAILED).then(({ data, error: loadError }) => {
      if (!active) return;
      const parsed = arcaCredentialsSchema.safeParse(data);
      setCredentials(parsed.success ? parsed.data : null);
      setStatusError(parsed.success ? null : (loadError ?? STATUS_FAILED));
    });
    return () => {
      active = false;
    };
  }, [attempt]);

  const query = async () => {
    const parsedInput = pointOfSaleSchema.safeParse(pointOfSale);
    setInvalid(!parsedInput.success);
    setError(null);
    setResult(null);
    if (!parsedInput.success) return;
    setQuerying(true);
    try {
      const response = await apiFetch("/api/arca/last-numbers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ point_of_sale: parsedInput.data }),
      });
      if (!response.ok) {
        setError(await apiErrorMessage(response, QUERY_FAILED));
        return;
      }
      const parsed = arcaLastNumbersSchema.safeParse(await response.json());
      if (parsed.success) setResult(parsed.data);
      else setError(QUERY_FAILED);
    } catch {
      setError(NETWORK_ERROR);
    } finally {
      setQuerying(false);
    }
  };

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void query();
  };

  return (
    <div className="mt-6 border-t pt-6">
      <h3 className="text-sm font-medium">Últimas facturas en ARCA de prueba</h3>

      {credentials ? (
        <CertificateStatus credentials={credentials} />
      ) : statusError ? (
        <div className="mt-2">
          <ErrorAlert message={statusError} onRetry={() => setAttempt((current) => current + 1)} />
        </div>
      ) : (
        <Skeleton className="mt-1 h-5 w-64 max-w-full" />
      )}

      {credentials?.state === "ready" && (
        <>
          <form onSubmit={handleSubmit} noValidate className="mt-4">
            <Label htmlFor="point_of_sale">Punto de venta</Label>
            <p id="point_of_sale_help" className="text-sm text-muted-foreground">
              Los primeros cinco dígitos del número de factura.
            </p>
            <div className="mt-2 flex items-center gap-2">
              <Input
                id="point_of_sale"
                inputMode="numeric"
                autoComplete="off"
                maxLength={5}
                placeholder="00002"
                value={pointOfSale}
                onChange={(event) => {
                  setPointOfSale(event.target.value);
                  setInvalid(false);
                }}
                aria-invalid={invalid}
                aria-describedby={invalid ? "point_of_sale_help point_of_sale_error" : "point_of_sale_help"}
                className="w-28 tabular-nums"
              />
              <Button type="submit" variant="outline" disabled={querying}>
                {querying ? "Consultando…" : "Consultar"}
              </Button>
            </div>
            {invalid && (
              <p id="point_of_sale_error" role="alert" className="mt-2 text-sm text-destructive">
                Ingresá un número entre 1 y 99998.
              </p>
            )}
          </form>

          <div aria-live="polite" aria-busy={querying}>
            {querying && (
              <p className="mt-4 text-sm text-muted-foreground">
                Consultando a ARCA. La primera vez puede tardar más de medio minuto.
              </p>
            )}
            {result && (
              <ul className="mt-4 divide-y">
                {result.results.map((item) => (
                  <ResultRow key={item.invoice_type} pointOfSale={result.point_of_sale} result={item} />
                ))}
              </ul>
            )}
          </div>
          {error && (
            <div className="mt-4">
              <ErrorAlert message={error} onRetry={() => void query()} />
            </div>
          )}
        </>
      )}
    </div>
  );
}
