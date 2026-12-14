/**
 * Monotributo windows on the dashboard. Figures come from the backend
 * (services/monotributo_status.py); this file only formats them.
 *
 * Alert colors are reserved for the exclusion window (category K): going over
 * your own category mid-semester is information for the next
 * recategorization, never a warning.
 */
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { TableCell, TableRow } from "@/components/ui/table";
import type {
  ExclusionLevel,
  Recategorization,
  UsageResponse,
  WindowTotals,
} from "@/lib/schemas/usage";

/** Display only: money stays a decimal string everywhere else. */
export function formatArs(value: string): string {
  return Number(value).toLocaleString("es-AR", {
    style: "currency",
    currency: "ARS",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

export function formatDate(iso: string): string {
  const [year, month, day] = iso.split("-");
  return `${day}/${month}/${year}`;
}

function formatPercent(value: number): string {
  return `${value.toLocaleString("es-AR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} %`;
}

const LEVEL_TEXT: Record<ExclusionLevel, string> = {
  safe: "Sin riesgo de exclusión",
  warning: "Atención: cerca del límite de la categoría K",
  danger: "Peligro: superar el límite de K excluye del régimen desde ese mismo día",
};

const LEVEL_BAR: Record<ExclusionLevel, string> = {
  safe: "bg-green-500",
  warning: "bg-yellow-500",
  danger: "bg-red-500",
};

const LEVEL_TEXT_COLOR: Record<ExclusionLevel, string> = {
  safe: "text-green-700 dark:text-green-400",
  warning: "text-yellow-700 dark:text-yellow-400",
  danger: "text-red-700 dark:text-red-400",
};

function PendingLine({ totals, withPendingPercentage }: { totals: WindowTotals; withPendingPercentage?: number }) {
  if (totals.pending_count === 0) {
    return null;
  }
  return (
    <p className="text-xs text-muted-foreground mt-2" data-testid={`pending-${totals.key}`}>
      Pendientes sin bloquear (no suman): {totals.pending_count} · {formatArs(totals.pending_total_ars)}
      {totals.pending_without_amount > 0 && ` (${totals.pending_without_amount} sin importe)`}
      {withPendingPercentage !== undefined && ` · con pendientes: ${formatPercent(withPendingPercentage)}`}
    </p>
  );
}

function WindowHeader({ totals }: { totals: WindowTotals }) {
  return (
    <>
      <div className="text-sm text-muted-foreground">{totals.title}</div>
      <div className="text-xs text-muted-foreground mb-2">{totals.period}</div>
      <div className="text-3xl font-bold">{formatArs(totals.locked_total_ars)}</div>
      <div className="text-xs text-muted-foreground mt-1">
        {totals.locked_count} {totals.locked_count === 1 ? "factura bloqueada" : "facturas bloqueadas"}
      </div>
    </>
  );
}

export function ExclusionCard({ data }: { data: UsageResponse }) {
  const totals = data.windows.exclusion;
  const { exclusion } = data;
  const width = Math.min(Math.max(exclusion.percentage, 0), 100);
  return (
    <Card className="p-6 gap-0" data-testid="exclusion-card">
      <WindowHeader totals={totals} />
      <div
        className="w-full h-2 bg-gray-200 dark:bg-gray-700 rounded-full overflow-hidden mt-4"
        role="progressbar"
        aria-label="Uso del límite de la categoría K"
        aria-valuenow={exclusion.percentage}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div className={`h-full ${LEVEL_BAR[exclusion.status]}`} style={{ width: `${width}%` }} />
      </div>
      <p className="text-sm mt-2">
        {formatPercent(exclusion.percentage)} del límite de la categoría K ({formatArs(exclusion.limit_k_ars)})
      </p>
      <p className={`text-sm font-medium mt-1 ${LEVEL_TEXT_COLOR[exclusion.status]}`}>
        {LEVEL_TEXT[exclusion.status]}
      </p>
      <PendingLine totals={totals} withPendingPercentage={exclusion.with_pending_percentage} />
      {exclusion.peak && (
        <p className={`text-xs mt-2 ${exclusion.peak.breached ? LEVEL_TEXT_COLOR.danger : "text-muted-foreground"}`}>
          Máximo histórico: {formatPercent(exclusion.peak.percentage)} de K al {formatDate(exclusion.peak.issue_date)}
          {exclusion.peak.breached && " (superó el límite de K)"}
        </p>
      )}
      {exclusion.unjudged.length > 0 && (
        <p className="text-xs text-muted-foreground mt-1">
          Sin tabla de categorías a su fecha: {exclusion.unjudged.join(", ")}
        </p>
      )}
    </Card>
  );
}

function CategoryLines({ recat }: { recat: Recategorization }) {
  if (!recat.projected_category) {
    return <p className="text-sm mt-3 text-muted-foreground">Sin tabla de categorías para esa fecha.</p>;
  }
  const over = recat.headroom_current_ars !== null && Number(recat.headroom_current_ars) < 0;
  return (
    <div className="text-sm mt-3 space-y-1">
      <p>
        Categoría proyectada: <strong>{recat.projected_category}</strong>
        {recat.exceeds_max && " (el total anualizado supera K: quedarías en K hasta la próxima recategorización)"}
      </p>
      {recat.headroom_next_ars !== null && (
        <p className="text-muted-foreground">
          Margen antes de pasar de {recat.projected_category}: {formatArs(recat.headroom_next_ars)}
        </p>
      )}
      {recat.current_category && recat.headroom_current_ars !== null ? (
        <p className="text-muted-foreground">
          {over
            ? `Superás el límite de tu categoría ${recat.current_category} por ${formatArs(
                String(-Number(recat.headroom_current_ars)),
              )}. No es una infracción: es información para la recategorización (vence el ${formatDate(recat.deadline)}).`
            : `Margen en tu categoría ${recat.current_category}: ${formatArs(recat.headroom_current_ars)}`}
        </p>
      ) : (
        <p className="text-muted-foreground">Elegí tu categoría actual en la tabla de abajo.</p>
      )}
      {recat.table_name && (
        <p className="text-xs text-muted-foreground">
          Con la tabla {recat.table_name}{" "}
          {recat.table_basis === "today" ? "vigente hoy" : "vigente al vencimiento"}.
        </p>
      )}
    </div>
  );
}

export function RecategorizationCard({
  totals,
  recat,
  activityStartMissing,
  testId,
}: {
  totals: WindowTotals;
  recat: Recategorization;
  activityStartMissing: boolean;
  testId: string;
}) {
  return (
    <Card className="p-6 gap-0" data-testid={testId}>
      <WindowHeader totals={totals} />
      {recat.applies ? (
        <>
          {recat.annualized && (
            <p className="text-sm mt-3">
              Anualizado ({recat.months_active} meses de actividad): <strong>{formatArs(recat.computed_total_ars)}</strong>
            </p>
          )}
          <CategoryLines recat={recat} />
        </>
      ) : (
        <p className="text-sm mt-3 text-muted-foreground">{recat.reason}</p>
      )}
      <PendingLine totals={totals} />
      {activityStartMissing && (
        <p className="text-xs text-muted-foreground mt-2">
          Cargá el inicio de actividad en{" "}
          <Link href="/settings" className="text-primary hover:underline">
            Settings
          </Link>{" "}
          para anualizar si tenés menos de 12 meses de actividad.
        </p>
      )}
    </Card>
  );
}

export function CategoryTableRows({
  data,
  onSelect,
}: {
  data: UsageResponse;
  onSelect: (letter: string) => void;
}) {
  return (
    <>
      {data.categories
        .slice()
        .reverse()
        .map((cat) => (
          <TableRow
            key={cat.category_letter}
            className={`cursor-pointer hover:bg-muted/50 focus-visible:bg-muted/50 outline-none ${
              cat.is_current ? "bg-primary/5" : ""
            }`}
            tabIndex={0}
            onClick={() => onSelect(cat.category_letter)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelect(cat.category_letter);
              }
            }}
          >
            <TableCell className="font-bold text-lg">{cat.category_letter}</TableCell>
            <TableCell className="text-right font-mono">{formatArs(cat.limit_ars)}</TableCell>
            <TableCell className="text-center text-sm">
              {cat.fits === null ? "—" : cat.fits ? "Alcanza" : "No alcanza"}
            </TableCell>
            <TableCell className="space-x-2">
              {cat.is_current && <Badge variant="default">Tu categoría</Badge>}
              {cat.is_projected && <Badge variant="outline">Proyectada</Badge>}
            </TableCell>
          </TableRow>
        ))}
    </>
  );
}
