"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { type UsageResponse, usageSchema } from "@/lib/schemas/usage";
import { type LoadResult, loadJson } from "@/lib/api";
import { ErrorAlert } from "@/components/error-alert";
import { CurrencyProvider, CurrencySwitch, UsdDisclaimer } from "@/components/currency";
import { Page, PageHeader } from "@/components/page";
import { Skeleton } from "@/components/ui/skeleton";
import {
  CategoryLadder,
  ExclusionPanel,
  RecategorizationPanel,
} from "@/components/monotributo-status";

type UsageResult = LoadResult<UsageResponse | null>;

const LOAD_ERROR = "No se pudo cargar el resumen";

async function requestUsage(): Promise<UsageResult> {
  const result = await loadJson<unknown>("/api/monotributo/usage", LOAD_ERROR);
  if (result.error !== null || result.data === null) {
    return { data: null, error: result.error ?? LOAD_ERROR };
  }
  const parsed = usageSchema.safeParse(result.data);
  return parsed.success
    ? { data: parsed.data, error: null }
    : { data: null, error: "El servidor respondió algo inesperado. Recargá la página." };
}

function DashboardSkeleton() {
  return (
    <div className="grid gap-4 lg:grid-cols-[3fr_2fr]" aria-busy="true" aria-label="Cargando el resumen">
      <Skeleton className="h-80" />
      <Skeleton className="h-80" />
      <Skeleton className="h-64" />
      <Skeleton className="h-64" />
    </div>
  );
}

export default function DashboardPage() {
  const [data, setData] = useState<UsageResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const applyUsage = (result: UsageResult) => {
    setData(result.data);
    setError(result.error);
    setLoading(false);
  };

  // Retry button: reset state, then load
  const fetchUsage = async () => {
    setLoading(true);
    setError(null);
    applyUsage(await requestUsage());
  };

  useEffect(() => {
    // State is applied in the promise callback, not in the effect body
    requestUsage().then(applyUsage);
  }, []);

  return (
    <CurrencyProvider>
      <Page>
        <PageHeader
          title={data?.company_name || "Resumen"}
          description={
            data && (
              <>
                {data.current_category ? `Categoría ${data.current_category}` : "Sin categoría elegida"}
                {", "}
                {data.income_type === "services" ? "locaciones y servicios" : "venta de bienes"}.{" "}
                <Link href="/settings" className="text-celeste underline-offset-4 hover:underline">
                  Cambiar
                </Link>
              </>
            )
          }
          actions={<CurrencySwitch />}
        />

        {loading ? (
          <DashboardSkeleton />
        ) : error ? (
          <div className="space-y-2">
            <ErrorAlert message={error} onRetry={fetchUsage} />
            <p className="text-sm text-muted-foreground">
              Si es la primera vez, cargá la tabla de categorías desde ARCA en{" "}
              <Link href="/monotributo" className="text-celeste underline-offset-4 hover:underline">
                Categorías
              </Link>
              .
            </p>
          </div>
        ) : data ? (
          <>
            {/*
              Phones: one column in priority order (exclusión, recategorización
              en curso, escalera, última). From lg up: two independent columns,
              so a tall panel never leaves a gap beside a short one.
            */}
            <div className="flex flex-col gap-4 lg:grid lg:grid-cols-[3fr_2fr] lg:items-start">
              <div className="contents lg:flex lg:flex-col lg:gap-4">
                <div className="order-1 lg:order-none">
                  <ExclusionPanel data={data} />
                </div>
                <div className="order-3 lg:order-none">
                  <CategoryLadder data={data} />
                </div>
              </div>
              <div className="contents lg:flex lg:flex-col lg:gap-4">
                <div className="order-2 lg:order-none">
                  <RecategorizationPanel
                    totals={data.windows.current_recategorization}
                    recat={data.recategorizations.current}
                    activityStartMissing={data.activity_start_date === null}
                    testId="current-recategorization-card"
                  />
                </div>
                <div className="order-4 lg:order-none">
                  <RecategorizationPanel
                    totals={data.windows.last_recategorization}
                    recat={data.recategorizations.last}
                    activityStartMissing={false}
                    testId="last-recategorization-card"
                  />
                </div>
              </div>
            </div>
            <p className="mt-6 text-sm text-muted-foreground">
              Los totales cuentan solo facturas bloqueadas; las que no están bloqueadas aparecen como pendientes.
            </p>
            <UsdDisclaimer className="mt-1" />
          </>
        ) : null}
      </Page>
    </CurrencyProvider>
  );
}
