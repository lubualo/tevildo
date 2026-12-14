"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  Table,
  TableBody,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { type UsageResponse, usageSchema } from "@/lib/schemas/usage";
import { type LoadResult, apiErrorMessage, apiFetch, loadJson } from "@/lib/api";
import { ErrorAlert } from "@/components/error-alert";
import {
  CategoryTableRows,
  ExclusionCard,
  RecategorizationCard,
} from "@/components/monotributo-status";

type UsageResult = LoadResult<UsageResponse | null>;

async function requestUsage(): Promise<UsageResult> {
  const result = await loadJson<unknown>("/api/monotributo/usage", "Failed to fetch usage data");
  if (result.error !== null || result.data === null) {
    return { data: null, error: result.error ?? "Failed to fetch usage data" };
  }
  const parsed = usageSchema.safeParse(result.data);
  return parsed.success
    ? { data: parsed.data, error: null }
    : { data: null, error: "Unexpected response from the server. Please reload." };
}

export default function DashboardPage() {
  const [data, setData] = useState<UsageResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const applyUsage = (result: UsageResult) => {
    setData(result.data);
    setError(result.error);
    setLoading(false);
  };

  // Reload (retry button, after actions): reset state, then load
  const fetchUsage = async () => {
    setLoading(true);
    setError(null);
    applyUsage(await requestUsage());
  };

  useEffect(() => {
    // State is applied in the promise callback, not in the effect body
    requestUsage().then(applyUsage);
  }, []);

  const handleCategoryClick = async (category: string) => {
    setActionError(null);
    try {
      const response = await apiFetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_category: category }),
      });
      if (!response.ok) {
        setActionError(await apiErrorMessage(response, "Failed to update category"));
        return;
      }
      await fetchUsage(); // Refresh to show new selection
    } catch {
      setActionError("Could not reach the server. Please try again.");
    }
  };

  if (loading) {
    return (
      <div className="container mx-auto p-8">
        <p>Loading dashboard...</p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="container mx-auto p-8">
        <ErrorAlert message={error} onRetry={fetchUsage} />
        <p className="text-sm text-muted-foreground mt-2">
          Make sure you&apos;ve updated categories from ARCA on the{" "}
          <Link href="/monotributo" className="text-primary hover:underline">
            categories page
          </Link>
        </p>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="container mx-auto p-8">
        <p className="text-muted-foreground">No data available</p>
      </div>
    );
  }

  const activityStartMissing = data.activity_start_date === null;

  return (
    <div className="container mx-auto p-8">
      {actionError && (
        <div className="mb-6">
          <ErrorAlert message={actionError} />
        </div>
      )}

      {/* Welcome Header */}
      <div className="mb-8">
        <h1 className="text-3xl font-bold">
          {data.company_name || "Welcome to Tevildo"}
        </h1>
        <p className="text-muted-foreground">
          Monotributo income tracking dashboard · {data.current_category ? `Categoría ${data.current_category}` : "Category not set"}
        </p>
      </div>

      {/* The windows ARCA uses (Annex Ley 24.977 arts. 9 and 20 a) */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 mb-8">
        <ExclusionCard data={data} />
        <RecategorizationCard
          totals={data.windows.current_recategorization}
          recat={data.recategorizations.current}
          activityStartMissing={activityStartMissing}
          testId="current-recategorization-card"
        />
        <RecategorizationCard
          totals={data.windows.last_recategorization}
          recat={data.recategorizations.last}
          activityStartMissing={false}
          testId="last-recategorization-card"
        />
      </div>

      {/* Category table (today's) */}
      <div>
        <h2 className="text-2xl font-semibold mb-1">Categorías</h2>
        <p className="text-sm text-muted-foreground mb-4">
          Tabla {data.table.name}, vigente desde el {data.table.valid_from.split("-").reverse().join("/")}.
          &ldquo;Alcanza&rdquo; compara el total de la recategorización en curso
          {data.recategorizations.current.annualized ? " (anualizado)" : ""}.
        </p>
        <div className="rounded-md border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-[100px]">Categoría</TableHead>
                <TableHead className="text-right">Límite anual</TableHead>
                <TableHead className="text-center">Recategorización en curso</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              <CategoryTableRows data={data} onSelect={handleCategoryClick} />
            </TableBody>
          </Table>
        </div>

        <div className="mt-4 text-sm text-muted-foreground">
          <p>
            <strong>Income type:</strong> {data.income_type === "services" ? "Services (Locaciones)" : "Goods (Venta de bienes)"}
          </p>
          <p className="mt-1">
            Click (or press Enter on) a category row to set it as your current category. Totals count locked
            invoices only; unlocked invoices are shown as pending.
          </p>
        </div>
      </div>
    </div>
  );
}
