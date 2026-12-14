"use client";

import { useEffect, useState } from "react";
import { ChevronDown, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Skeleton } from "@/components/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { type CurrentCategoriesResponse, type MonotributoCategoryLimit } from "@/lib/schemas/monotributo";
import { usageSchema } from "@/lib/schemas/usage";
import { type LoadResult, NETWORK_ERROR, apiErrorMessage, apiFetch, loadJson } from "@/lib/api";
import { formatDate, formatNumber } from "@/lib/format";
import { ErrorAlert } from "@/components/error-alert";
import { CurrencyProvider, CurrencySwitch, Money, PerMonth, UsdDisclaimer } from "@/components/currency";
import { Page, PageHeader } from "@/components/page";
import { cn } from "@/lib/utils";

type View = "income" | "monthly" | "physical";
type IncomeType = "services" | "goods";

/** Where the user stands, from the usage endpoint (optional: only for highlights). */
interface Standing {
  incomeType: IncomeType;
  current: string | null;
  projected: string | null;
}

const VIEWS: { value: View; label: string }[] = [
  { value: "income", label: "Ingresos" },
  { value: "monthly", label: "Cuota mensual" },
  { value: "physical", label: "Límites físicos" },
];

const LOAD_ERROR = "No se pudo cargar la tabla de categorías";

// A 404 means a fresh install with no table yet: the page then offers to load it from ARCA.
const requestCategories = () =>
  loadJson<CurrentCategoriesResponse>("/api/monotributo/categories/current", LOAD_ERROR, { notFoundAsNull: true });

async function requestStanding(): Promise<Standing | null> {
  const result = await loadJson<unknown>("/api/monotributo/usage", LOAD_ERROR);
  const parsed = usageSchema.safeParse(result.data);
  if (!parsed.success) return null;
  return {
    incomeType: parsed.data.income_type,
    current: parsed.data.current_category,
    projected: parsed.data.categories.find((cat) => cat.is_projected)?.category_letter ?? null,
  };
}

function monthly(cat: MonotributoCategoryLimit, type: IncomeType) {
  return type === "services"
    ? {
        tax: cat.integrated_tax_services,
        pension: cat.pension_contribution_services,
        health: cat.social_security_services,
        total: cat.total_monthly_services,
      }
    : {
        tax: cat.integrated_tax_goods,
        pension: cat.pension_contribution_goods,
        health: cat.social_security_goods,
        total: cat.total_monthly_goods,
      };
}

function MaybeMoney({ value }: { value: number | null }) {
  return value === null ? <span className="text-muted-foreground">—</span> : <Money ars={value} />;
}

/** The annual limit, with what it means per month underneath. */
function IncomeLimit({ annual }: { annual: number }) {
  return (
    <>
      <Money ars={annual} className="font-medium" />
      <PerMonth annual={annual} className="block text-xs text-muted-foreground" />
    </>
  );
}

function standingLabel(letter: string, standing: Standing | null): string | null {
  if (!standing) return null;
  const labels = [letter === standing.current && "Tu categoría", letter === standing.projected && "Proyectada"];
  return labels.filter(Boolean).join(" y ") || null;
}

function LetterCell({ letter, standing }: { letter: string; standing: Standing | null }) {
  const label = standingLabel(letter, standing);
  return (
    <div className="flex items-center gap-2">
      <span className={cn("w-4 font-semibold", letter === standing?.current && "text-celeste")}>{letter}</span>
      {label && <span className="hidden text-xs text-muted-foreground sm:inline">{label}</span>}
    </div>
  );
}

function rowTone(letter: string, standing: Standing | null): string {
  if (letter === standing?.current) return "bg-celeste-tint/70 hover:bg-celeste-tint";
  if (letter === standing?.projected) return "bg-wash/70";
  return "";
}

function CategoryTable({
  categories,
  view,
  incomeType,
  standing,
}: {
  categories: MonotributoCategoryLimit[];
  view: View;
  incomeType: IncomeType;
  standing: Standing | null;
}) {
  const headers: Record<View, string[]> = {
    income: ["Límite anual de ingresos", "Cuota mensual"],
    monthly: ["Impuesto integrado", "Jubilación", "Obra social", "Total"],
    physical: ["Superficie", "Energía al año", "Alquileres al año"],
  };
  // Phones: the monthly breakdown folds into expandable rows below
  const hideOnPhone = view === "monthly";

  return (
    <div className={cn("overflow-x-auto rounded-panel border bg-surface", hideOnPhone && "hidden sm:block")}>
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead className="pl-4">Categoría</TableHead>
            {headers[view].map((header, index) => (
              <TableHead
                key={header}
                className={cn("text-right", index === headers[view].length - 1 && "pr-4")}
              >
                {header}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {categories.map((cat) => {
            const fee = monthly(cat, incomeType);
            return (
              <TableRow key={cat.category_letter} className={rowTone(cat.category_letter, standing)}>
                <TableCell className="pl-4">
                  <LetterCell letter={cat.category_letter} standing={standing} />
                </TableCell>
                {view === "income" && (
                  <>
                    <TableCell className="text-right">
                      <IncomeLimit
                        annual={incomeType === "services" ? cat.annual_income_limit_services : cat.annual_income_limit_goods}
                      />
                    </TableCell>
                    <TableCell className="pr-4 text-right">
                      <MaybeMoney value={fee.total} />
                    </TableCell>
                  </>
                )}
                {view === "monthly" && (
                  <>
                    <TableCell className="text-right"><MaybeMoney value={fee.tax} /></TableCell>
                    <TableCell className="text-right"><MaybeMoney value={fee.pension} /></TableCell>
                    <TableCell className="text-right"><MaybeMoney value={fee.health} /></TableCell>
                    <TableCell className="pr-4 text-right font-medium"><MaybeMoney value={fee.total} /></TableCell>
                  </>
                )}
                {view === "physical" && (
                  <>
                    <TableCell className="text-right tabular-nums">
                      {cat.surface_limit_m2 === null ? "—" : `${formatNumber(cat.surface_limit_m2)} m²`}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {cat.electricity_limit_kwh === null ? "—" : `${formatNumber(cat.electricity_limit_kwh)} kWh`}
                    </TableCell>
                    <TableCell className="pr-4 text-right"><MaybeMoney value={cat.annual_rent_limit_ars} /></TableCell>
                  </>
                )}
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

/** Phones, monthly view: the total per category; tap to see what it is made of. */
function MonthlyList({
  categories,
  incomeType,
  standing,
}: {
  categories: MonotributoCategoryLimit[];
  incomeType: IncomeType;
  standing: Standing | null;
}) {
  return (
    <ul className="divide-y rounded-panel border bg-surface sm:hidden">
      {categories.map((cat) => {
        const fee = monthly(cat, incomeType);
        const label = standingLabel(cat.category_letter, standing);
        return (
          <li key={cat.category_letter} className={rowTone(cat.category_letter, standing)}>
            <details className="group">
              <summary className="flex cursor-pointer list-none items-center gap-3 px-4 py-3 focus-visible:bg-wash focus-visible:outline-none [&::-webkit-details-marker]:hidden">
                <span className={cn("w-4 font-semibold", cat.category_letter === standing?.current && "text-celeste")}>
                  {cat.category_letter}
                </span>
                <span className="flex-1 text-xs text-muted-foreground">{label}</span>
                <span className="text-sm font-medium">
                  <MaybeMoney value={fee.total} />
                </span>
                <ChevronDown className="size-4 text-muted-foreground transition-transform group-open:rotate-180" aria-hidden="true" />
              </summary>
              <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-1 px-4 pb-3 pl-11 text-sm">
                <dt className="text-muted-foreground">Impuesto integrado</dt>
                <dd className="text-right"><MaybeMoney value={fee.tax} /></dd>
                <dt className="text-muted-foreground">Jubilación</dt>
                <dd className="text-right"><MaybeMoney value={fee.pension} /></dd>
                <dt className="text-muted-foreground">Obra social</dt>
                <dd className="text-right"><MaybeMoney value={fee.health} /></dd>
              </dl>
            </details>
          </li>
        );
      })}
    </ul>
  );
}

export default function MonotributoPage() {
  const [data, setData] = useState<CurrentCategoriesResponse | null>(null);
  const [standing, setStanding] = useState<Standing | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [updating, setUpdating] = useState(false);
  const [updateError, setUpdateError] = useState<string | null>(null);
  const [view, setView] = useState<View>("income");
  const [incomeTypeChoice, setIncomeTypeChoice] = useState<IncomeType | null>(null);

  const applyCategories = (result: LoadResult<CurrentCategoriesResponse | null>) => {
    setData(result.data);
    setError(result.error);
    setLoading(false);
  };

  // Retry button and after an ARCA update: reset state, then load
  const fetchCategories = async () => {
    setLoading(true);
    setError(null);
    const [categories, current] = await Promise.all([requestCategories(), requestStanding()]);
    setStanding(current);
    applyCategories(categories);
  };

  useEffect(() => {
    // State is applied in the promise callbacks, not in the effect body
    requestCategories().then(applyCategories);
    requestStanding().then(setStanding);
  }, []);

  const handleUpdate = async () => {
    setUpdating(true);
    setUpdateError(null);
    try {
      const response = await apiFetch("/api/monotributo/categories/update", { method: "POST" });
      if (!response.ok) {
        setUpdateError(await apiErrorMessage(response, "No se pudo actualizar desde ARCA"));
        return;
      }
      const result = await response.json();
      if (result.status === "up_to_date") {
        toast.success("La tabla ya está al día con ARCA");
      } else if (result.status === "updated") {
        toast.success(`Tabla actualizada: ${result.old_version} → ${result.new_version}`, {
          description: `${result.categories_count} categorías`,
        });
        await fetchCategories();
      } else if (result.status === "created") {
        toast.success(`Tabla cargada: ${result.version_name}`, { description: `${result.categories_count} categorías` });
        await fetchCategories();
      }
    } catch {
      setUpdateError(NETWORK_ERROR);
    } finally {
      setUpdating(false);
    }
  };

  const updateButton = (label: string) => (
    <Button onClick={handleUpdate} disabled={updating} variant={data ? "outline" : "default"}>
      <RefreshCw className={cn(updating && "animate-spin")} aria-hidden="true" />
      {updating ? "Consultando ARCA…" : label}
    </Button>
  );

  if (loading) {
    return (
      <Page>
        <Skeleton className="mb-8 h-12 w-72" />
        <Skeleton className="h-96" />
      </Page>
    );
  }

  if (error) {
    return (
      <Page>
        <ErrorAlert message={error} onRetry={fetchCategories} />
      </Page>
    );
  }

  if (!data) {
    return (
      <Page>
        <PageHeader
          title="Categorías"
          description="Todavía no hay una tabla de categorías. Cargá la vigente desde ARCA para empezar a seguir tus totales."
        />
        <div className="space-y-3">
          <ErrorAlert message={updateError} />
          {updateButton("Cargar categorías desde ARCA")}
        </div>
      </Page>
    );
  }

  const incomeType = incomeTypeChoice ?? standing?.incomeType ?? "services";
  const showsMoney = view !== "physical" || data.categories.some((cat) => cat.annual_rent_limit_ars !== null);

  return (
    <CurrencyProvider>
      <Page>
        <PageHeader
          title="Categorías"
          description={
            <>
              Tabla {data.version.name}, vigente desde el {formatDate(data.version.valid_from)}.
              {data.version.notes && <span className="block">{data.version.notes}</span>}
            </>
          }
          actions={updateButton("Actualizar desde ARCA")}
        />

        {updateError && (
          <div className="mb-4">
            <ErrorAlert message={updateError} />
          </div>
        )}

        <div className="mb-4 flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div className="flex flex-wrap gap-2">
            <div className="max-w-full overflow-x-auto">
              <ToggleGroup
                type="single"
                value={view}
                onValueChange={(value) => value && setView(value as View)}
                aria-label="Qué mostrar"
              >
                {VIEWS.map((item) => (
                  <ToggleGroupItem key={item.value} value={item.value}>
                    {item.label}
                  </ToggleGroupItem>
                ))}
              </ToggleGroup>
            </div>
            {view !== "physical" && (
              <ToggleGroup
                type="single"
                value={incomeType}
                onValueChange={(value) => value && setIncomeTypeChoice(value as IncomeType)}
                aria-label="Tipo de actividad"
              >
                <ToggleGroupItem value="services">Servicios</ToggleGroupItem>
                <ToggleGroupItem value="goods">Bienes</ToggleGroupItem>
              </ToggleGroup>
            )}
          </div>
          {showsMoney && <CurrencySwitch />}
        </div>

        <CategoryTable categories={data.categories} view={view} incomeType={incomeType} standing={standing} />
        {view === "monthly" && <MonthlyList categories={data.categories} incomeType={incomeType} standing={standing} />}

        <p className="mt-4 text-sm text-muted-foreground">
          {view === "income" &&
            "Si tus ingresos de los últimos 12 meses superan el límite de K, quedás excluido del régimen."}
          {view === "monthly" && "Lo que pagás por mes en cada categoría."}
          {view === "physical" && "Además de los ingresos, ARCA limita la superficie, la energía y los alquileres."}
        </p>
        <UsdDisclaimer className="mt-1" />
      </Page>
    </CurrencyProvider>
  );
}
