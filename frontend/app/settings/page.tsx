"use client";

import { useEffect, useState } from "react";
import { Download, LogOut } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { type UserSettings } from "@/lib/schemas/settings";
import { NETWORK_ERROR, apiErrorMessage, apiFetch, downloadFile, logout } from "@/lib/api";
import { ArcaConnection } from "@/components/arca-connection";
import { ErrorAlert } from "@/components/error-alert";
import { Page, PageHeader, Panel } from "@/components/page";

const CATEGORY_LETTERS = ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K"];

type ExportKind = "excel" | "zip" | "backup";

const EXPORTS: { kind: ExportKind; label: string; busy: string; description: string; fallbackName: string }[] = [
  {
    kind: "excel",
    label: "Reporte en Excel",
    busy: "Preparando el Excel…",
    description: "Las ventanas del Monotributo (exclusión y recategorizaciones) con sus facturas bloqueadas y el detalle por mes.",
    fallbackName: "tevildo-report.xlsx",
  },
  {
    kind: "zip",
    label: "ZIP con los PDF",
    busy: "Preparando el ZIP…",
    description: "Los PDF de las facturas bloqueadas de esas ventanas, agrupados por mes, más el Excel. Para tu contador.",
    fallbackName: "tevildo-invoices.zip",
  },
  {
    kind: "backup",
    label: "Copia de seguridad completa",
    busy: "Preparando la copia…",
    description: "Todas las facturas en cualquier estado, sus PDF y los datos.",
    fallbackName: "tevildo-backup.zip",
  },
];

export default function SettingsPage() {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exporting, setExporting] = useState<ExportKind | null>(null);

  const [companyName, setCompanyName] = useState("");
  const [incomeType, setIncomeType] = useState<"services" | "goods">("services");
  const [currentCategory, setCurrentCategory] = useState<string>("");
  const [activityStart, setActivityStart] = useState("");
  const [issuerAddress, setIssuerAddress] = useState("");
  const [grossIncomeId, setGrossIncomeId] = useState("");

  const applySettings = (data: UserSettings) => {
    setCompanyName(data.company_name || "");
    setIncomeType(data.income_type);
    setCurrentCategory(data.current_category || "");
    setActivityStart(data.activity_start_date || "");
    setIssuerAddress(data.issuer_address || "");
    setGrossIncomeId(data.gross_income_id || "");
  };

  useEffect(() => {
    const fetchSettings = async () => {
      try {
        const response = await apiFetch("/api/settings");
        if (!response.ok) {
          setError(await apiErrorMessage(response, "No se pudieron cargar los ajustes"));
          return;
        }
        applySettings(await response.json());
      } catch {
        setError(NETWORK_ERROR);
      } finally {
        setLoading(false);
      }
    };
    fetchSettings();
  }, []);

  const handleSave = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const response = await apiFetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          company_name: companyName || null,
          income_type: incomeType,
          current_category: currentCategory || null,
          activity_start_date: activityStart || null,
          issuer_address: issuerAddress || null,
          gross_income_id: grossIncomeId || null,
        }),
      });
      if (!response.ok) {
        setError(await apiErrorMessage(response, "No se pudieron guardar los ajustes"));
        return;
      }
      applySettings(await response.json());
      toast.success("Ajustes guardados");
    } catch {
      setError(NETWORK_ERROR);
    } finally {
      setSaving(false);
    }
  };

  const handleExport = async (kind: ExportKind, fallbackName: string) => {
    setExporting(kind);
    setExportError(null);
    try {
      setExportError(await downloadFile(`/api/reports/${kind}`, fallbackName));
    } finally {
      setExporting(null);
    }
  };

  if (loading) {
    return (
      <Page className="max-w-2xl">
        <Skeleton className="mb-8 h-12 w-48" />
        <Skeleton className="mb-4 h-40" />
        <Skeleton className="h-72" />
      </Page>
    );
  }

  return (
    <Page className="max-w-2xl">
      <PageHeader title="Ajustes" description="Tus datos, tu situación en el Monotributo y las exportaciones." />

      <form onSubmit={handleSave} className="space-y-4">
        {error && <ErrorAlert message={error} />}

        <Panel aria-labelledby="profile-title">
          <h2 id="profile-title" className="mb-4 text-base font-semibold">
            Tus datos
          </h2>
          <Label htmlFor="company_name">Nombre</Label>
          <p id="company_name_help" className="text-sm text-muted-foreground">
            Aparece en el resumen y en los reportes.
          </p>
          <Input
            id="company_name"
            aria-describedby="company_name_help"
            placeholder="Tu nombre o el de tu empresa"
            value={companyName}
            onChange={(e) => setCompanyName(e.target.value)}
            className="mt-2"
          />

          <h3 className="mt-6 text-sm font-medium">Para las facturas que emitís</h3>
          <p className="text-sm text-muted-foreground">
            ARCA pide que figuren en cada factura, junto con tu nombre y tu inicio de actividad.
          </p>
          <div className="mt-3 grid gap-4 sm:grid-cols-[1fr_12rem]">
            <div>
              <Label htmlFor="issuer_address">Domicilio comercial</Label>
              <Input
                id="issuer_address"
                placeholder="Calle 123, Ciudad, Provincia"
                value={issuerAddress}
                onChange={(e) => setIssuerAddress(e.target.value)}
                maxLength={300}
                className="mt-1.5"
              />
            </div>
            <div>
              <Label htmlFor="gross_income_id">Ingresos brutos</Label>
              <Input
                id="gross_income_id"
                placeholder="Número o Exento"
                value={grossIncomeId}
                onChange={(e) => setGrossIncomeId(e.target.value)}
                maxLength={50}
                className="mt-1.5"
              />
            </div>
          </div>
        </Panel>

        <Panel aria-labelledby="monotributo-title" className="space-y-6">
          <h2 id="monotributo-title" className="text-base font-semibold">
            Monotributo
          </h2>

          <fieldset>
            <legend className="text-sm font-medium">Tipo de actividad</legend>
            <p className="text-sm text-muted-foreground">Define qué límites de la tabla se aplican.</p>
            <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:gap-6">
              {(
                [
                  ["services", "Locaciones y servicios"],
                  ["goods", "Venta de bienes"],
                ] as const
              ).map(([value, label]) => (
                <label key={value} className="flex cursor-pointer items-center gap-2 text-sm">
                  <input
                    type="radio"
                    name="income_type"
                    value={value}
                    checked={incomeType === value}
                    onChange={() => setIncomeType(value)}
                    className="size-4 accent-ink"
                  />
                  {label}
                </label>
              ))}
            </div>
          </fieldset>

          <div>
            <Label htmlFor="current_category">Tu categoría actual</Label>
            <p id="current_category_help" className="text-sm text-muted-foreground">
              La que tenés hoy en ARCA. El resumen calcula tu margen contra ella.
            </p>
            <Select value={currentCategory} onValueChange={setCurrentCategory}>
              <SelectTrigger id="current_category" aria-describedby="current_category_help" className="mt-2 w-40">
                <SelectValue placeholder="Elegí" />
              </SelectTrigger>
              <SelectContent>
                {CATEGORY_LETTERS.map((letter) => (
                  <SelectItem key={letter} value={letter}>
                    Categoría {letter}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div>
            <Label htmlFor="activity_start_date">Inicio de actividad</Label>
            <p className="text-sm text-muted-foreground" id="activity_start_help">
              Con menos de 12 meses de actividad, ARCA anualiza tus ingresos en cada recategorización (una vez cumplido
              un semestre calendario completo). Dejalo vacío si tenés 12 meses o más.
            </p>
            <Input
              id="activity_start_date"
              type="date"
              aria-describedby="activity_start_help"
              value={activityStart}
              onChange={(e) => setActivityStart(e.target.value)}
              className="mt-2 w-48"
            />
          </div>
        </Panel>

        <div className="flex justify-end">
          <Button type="submit" disabled={saving} className="w-full sm:w-auto">
            {saving ? "Guardando…" : "Guardar ajustes"}
          </Button>
        </div>
      </form>

      <Panel aria-labelledby="exports-title" className="mt-8">
        <h2 id="exports-title" className="text-base font-semibold">
          Exportar
        </h2>
        <p className="mb-4 text-sm text-muted-foreground">Descargas para tu contador y para guardar.</p>
        <ErrorAlert message={exportError} />
        <ul className="divide-y">
          {EXPORTS.map((item) => (
            <li key={item.kind} className="flex flex-col gap-2 py-4 first:pt-0 last:pb-0 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
              <div>
                <p className="text-sm font-medium">{item.label}</p>
                <p className="text-sm text-muted-foreground">{item.description}</p>
              </div>
              <Button
                variant="outline"
                size="sm"
                disabled={exporting !== null}
                onClick={() => handleExport(item.kind, item.fallbackName)}
                className="shrink-0"
              >
                <Download aria-hidden="true" />
                {exporting === item.kind ? item.busy : "Descargar"}
              </Button>
            </li>
          ))}
        </ul>
      </Panel>

      <ArcaConnection className="mt-4" />

      <Panel className="mt-4 flex items-center justify-between gap-4 md:hidden">
        <p className="text-sm text-muted-foreground">Cerrá la sesión en este dispositivo.</p>
        <Button variant="outline" size="sm" onClick={logout}>
          <LogOut aria-hidden="true" />
          Salir
        </Button>
      </Panel>
    </Page>
  );
}
