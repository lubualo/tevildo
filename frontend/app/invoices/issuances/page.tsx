"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ChevronLeft, Send } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorAlert } from "@/components/error-alert";
import { TestBadge } from "@/components/invoice-status";
import { IssuanceStatus, IssuanceTitle } from "@/components/issuance-status";
import { Page, PageHeader } from "@/components/page";
import { loadJson } from "@/lib/api";
import { formatDate, formatInCurrency } from "@/lib/format";
import { isTest, issuanceListSchema, type Issuance } from "@/lib/schemas/issuance";

const LOAD_FAILED = "No se pudieron cargar las emisiones";

type Loaded = { issuances: Issuance[]; error: string | null };

async function requestIssuances(): Promise<Loaded> {
  const result = await loadJson<unknown>("/api/issuance", LOAD_FAILED);
  if (result.error) return { issuances: [], error: result.error };
  const parsed = issuanceListSchema.safeParse(result.data);
  return parsed.success ? { issuances: parsed.data, error: null } : { issuances: [], error: LOAD_FAILED };
}

function IssueButton() {
  return (
    <Button asChild>
      <Link href="/invoices/issue">
        <Send aria-hidden="true" />
        Emitir factura
      </Link>
    </Button>
  );
}

function EmptyState() {
  return (
    <div className="flex flex-col items-start gap-4 rounded-panel border border-dashed bg-surface p-8 sm:items-center sm:text-center">
      <Send className="size-6 text-muted-foreground" aria-hidden="true" />
      <div>
        <p className="font-medium">Todavía no emitiste ninguna factura</p>
        <p className="text-sm text-muted-foreground">Acá queda cada intento, con lo que respondió ARCA.</p>
      </div>
      <IssueButton />
    </div>
  );
}

function IssuanceRow({ issuance }: { issuance: Issuance }) {
  return (
    <li>
      <Link
        href={`/invoices/issuances/${issuance.id}`}
        className="flex items-start justify-between gap-3 px-4 py-3 hover:bg-wash focus-visible:bg-wash focus-visible:outline-none sm:px-5"
      >
        <div className="min-w-0">
          <p className="text-sm font-medium tabular-nums">
            <IssuanceTitle issuance={issuance} />
          </p>
          <p className="truncate text-sm text-muted-foreground">{issuance.client_name}</p>
          {issuance.cancels && (
            <p className="text-sm text-muted-foreground tabular-nums">
              Anula la factura <span className="whitespace-nowrap">{issuance.cancels.number_text}</span>
            </p>
          )}
          {issuance.credit_note?.state === "authorized" && (
            <p className="text-sm text-muted-foreground tabular-nums">
              Anulada por la nota de crédito{" "}
              <span className="whitespace-nowrap">{issuance.credit_note.number_text}</span>
            </p>
          )}
          <p className="mt-1 text-xs text-muted-foreground tabular-nums">{formatDate(issuance.issue_date)}</p>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1.5 text-right text-sm">
          <span className="tabular-nums">{formatInCurrency(issuance.total, issuance.currency)}</span>
          <span className="flex flex-wrap justify-end gap-1.5">
            <IssuanceStatus issuance={issuance} />
            {isTest(issuance.environment) && <TestBadge issued={issuance.state === "authorized"} />}
          </span>
        </div>
      </Link>
    </li>
  );
}

export default function IssuancesPage() {
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  useEffect(() => {
    requestIssuances().then(setLoaded);
  }, []);

  const retry = async () => {
    setLoaded(null);
    setLoaded(await requestIssuances());
  };

  return (
    <Page className="max-w-3xl">
      <Link
        href="/invoices"
        className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="size-4" aria-hidden="true" />
        Facturas
      </Link>
      <PageHeader
        title="Emisiones"
        description="Cada intento de emitir una factura o una nota de crédito en ARCA y cómo terminó. Las que esperan algo de vos van primero."
        actions={loaded && loaded.issuances.length > 0 && <IssueButton />}
      />
      {loaded === null ? (
        <div className="space-y-2" aria-busy="true" aria-label="Cargando emisiones">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-[4.5rem]" />
          ))}
        </div>
      ) : loaded.error ? (
        <ErrorAlert message={loaded.error} onRetry={retry} />
      ) : loaded.issuances.length === 0 ? (
        <EmptyState />
      ) : (
        <ul className="divide-y rounded-panel border bg-surface">
          {loaded.issuances.map((issuance) => (
            <IssuanceRow key={issuance.id} issuance={issuance} />
          ))}
        </ul>
      )}
    </Page>
  );
}
