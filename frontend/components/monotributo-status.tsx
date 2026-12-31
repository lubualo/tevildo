"use client";

/**
 * Monotributo windows on the dashboard. Figures come from the backend
 * (services/monotributo_status.py); this file only lays them out. Positions
 * on the bars are display geometry, never fiscal math.
 *
 * Status colors are reserved for the exclusion window (category K): going
 * over your own category mid-semester is information for the next
 * recategorization, never a warning.
 */
import Link from "next/link";
import { TriangleAlert } from "lucide-react";
import { Money, PerMonth, useMoneyFormatter } from "@/components/currency";
import { Panel } from "@/components/page";
import { formatDate, formatPercent } from "@/lib/format";
import type {
  ExclusionLevel,
  Recategorization,
  UsageResponse,
  WindowTotals,
} from "@/lib/schemas/usage";
import { cn } from "@/lib/utils";

const PERCENT = 100;

function clampPercent(value: number): number {
  return Math.min(Math.max(value, 0), PERCENT);
}

const LEVEL_TEXT: Record<ExclusionLevel, string> = {
  safe: "Sin riesgo de exclusión",
  warning: "Atención: cerca del límite de la categoría K",
  danger: "Peligro: superar el límite de K excluye del régimen desde ese mismo día",
};

const LEVEL_FILL: Record<ExclusionLevel, string> = {
  safe: "bg-status-ok",
  warning: "bg-status-warning",
  danger: "bg-status-danger",
};

const LEVEL_TONE: Record<ExclusionLevel, string> = {
  safe: "text-status-ok",
  warning: "text-status-warning bg-status-warning-tint",
  danger: "text-status-danger bg-status-danger-tint",
};

function lockedCount(count: number): string {
  return `${count} ${count === 1 ? "factura bloqueada" : "facturas bloqueadas"}`;
}

function WindowHeading({ totals, id }: { totals: WindowTotals; id: string }) {
  return (
    <div>
      <h2 id={id} className="text-base font-semibold">
        {totals.title}
      </h2>
      <p className="text-sm text-muted-foreground">{totals.period}</p>
    </div>
  );
}

function PendingLine({ totals, withPendingPercentage }: { totals: WindowTotals; withPendingPercentage?: number }) {
  const format = useMoneyFormatter();
  if (totals.pending_count === 0) {
    return null;
  }
  return (
    <p className="mt-3 text-xs text-muted-foreground" data-testid={`pending-${totals.key}`}>
      Sin bloquear (todavía no suman): {totals.pending_count} {totals.pending_count === 1 ? "factura" : "facturas"} por{" "}
      <span className="tabular-nums">{format(totals.pending_total_ars)}</span>
      {totals.pending_without_amount > 0 && `, ${totals.pending_without_amount} sin importe`}
      {withPendingPercentage !== undefined && `. Con ellas llegarías al ${formatPercent(withPendingPercentage)} de K.`}
    </p>
  );
}

/** Invoices of the window that a credit note cancelled: said so the totals can be explained. */
function CancelledLine({ totals }: { totals: WindowTotals }) {
  if (totals.cancelled_count === 0) {
    return null;
  }
  return (
    <p className="mt-3 text-xs text-muted-foreground" data-testid={`cancelled-${totals.key}`}>
      Anuladas por nota de crédito (no suman): {totals.cancelled_count}{" "}
      {totals.cancelled_count === 1 ? "factura" : "facturas"}
    </p>
  );
}

/** The exclusion window: the one real alert. A runway from zero to category K. */
export function ExclusionPanel({ data }: { data: UsageResponse }) {
  const totals = data.windows.exclusion;
  const { exclusion } = data;
  const lockedWidth = clampPercent(exclusion.percentage);
  const pendingWidth = clampPercent(exclusion.with_pending_percentage) - lockedWidth;
  const alerting = exclusion.status !== "safe";

  return (
    <Panel data-testid="exclusion-card" aria-labelledby="exclusion-title">
      <WindowHeading totals={totals} id="exclusion-title" />
      <p className="mt-5 text-[2.5rem] leading-none font-semibold tracking-tight">
        <Money ars={totals.locked_total_ars} />
      </p>
      <p className="mt-2 text-sm text-muted-foreground">{lockedCount(totals.locked_count)}</p>

      <div className="mt-6">
        <div
          className="relative h-3 overflow-hidden rounded-full bg-wash"
          role="progressbar"
          aria-label="Uso del límite de la categoría K"
          aria-valuenow={exclusion.percentage}
          aria-valuemin={0}
          aria-valuemax={PERCENT}
          aria-valuetext={`${formatPercent(exclusion.percentage)} del límite de la categoría K`}
        >
          <div className={cn("h-full rounded-full", LEVEL_FILL[exclusion.status])} style={{ width: `${lockedWidth}%` }} />
          {pendingWidth > 0 && (
            <div
              className="hatched absolute inset-y-0 text-slate/35"
              style={{ left: `${lockedWidth}%`, width: `${pendingWidth}%` }}
              title="Facturas sin bloquear"
            />
          )}
        </div>
        <div className="mt-2 flex justify-between text-xs text-muted-foreground">
          <span>0</span>
          <span>
            Límite K: <Money ars={exclusion.limit_k_ars} />
          </span>
        </div>
      </div>

      <p className="mt-4 text-sm">
        <span className="font-medium tabular-nums">{formatPercent(exclusion.percentage)}</span> del límite de la categoría K
      </p>
      <p
        className={cn(
          "mt-2 flex items-start gap-2 text-sm font-medium",
          alerting && "rounded-md px-3 py-2",
          LEVEL_TONE[exclusion.status],
        )}
      >
        {alerting && <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />}
        {LEVEL_TEXT[exclusion.status]}
      </p>

      <PendingLine totals={totals} withPendingPercentage={exclusion.with_pending_percentage} />
      <CancelledLine totals={totals} />
      {exclusion.peak && (
        <p className={cn("mt-2 text-xs", exclusion.peak.breached ? "text-status-danger" : "text-muted-foreground")}>
          Máximo histórico: {formatPercent(exclusion.peak.percentage)} de K al {formatDate(exclusion.peak.issue_date)}
          {exclusion.peak.breached && " (superó el límite de K)"}
        </p>
      )}
      {exclusion.unjudged.length > 0 && (
        <p className="mt-1 text-xs text-muted-foreground">
          Sin tabla de categorías a su fecha: {exclusion.unjudged.join(", ")}
        </p>
      )}
    </Panel>
  );
}

function CategoryLines({ recat }: { recat: Recategorization }) {
  const format = useMoneyFormatter();
  if (!recat.projected_category) {
    return <p className="mt-4 text-sm text-muted-foreground">Sin tabla de categorías para esa fecha.</p>;
  }
  const over = recat.headroom_current_ars !== null && Number(recat.headroom_current_ars) < 0;
  return (
    <dl className="mt-4 space-y-3 text-sm">
      <div>
        <dt className="text-muted-foreground">Categoría proyectada</dt>
        <dd className="mt-0.5 text-2xl font-semibold" data-testid="projected-category">
          {recat.projected_category}
        </dd>
        {recat.exceeds_max && (
          <dd className="mt-1 text-muted-foreground">
            El total anualizado supera K: quedarías en K hasta la próxima recategorización.
          </dd>
        )}
      </div>
      {recat.headroom_next_ars !== null && (
        <div>
          <dt className="text-muted-foreground">Margen antes de pasar de {recat.projected_category}</dt>
          <dd className="mt-0.5 font-medium tabular-nums">{format(recat.headroom_next_ars)}</dd>
        </div>
      )}
      <div>
        <dt className="text-muted-foreground">Tu categoría actual</dt>
        <dd className="mt-0.5">
          {recat.current_category && recat.headroom_current_ars !== null ? (
            over ? (
              <>
                Superás el límite de {recat.current_category} por{" "}
                <span className="font-medium tabular-nums">{format(String(-Number(recat.headroom_current_ars)))}</span>. No es una
                infracción: es información para la recategorización (vence el {formatDate(recat.deadline)}).
              </>
            ) : (
              <>
                {recat.current_category}, con un margen de{" "}
                <span className="font-medium tabular-nums">{format(recat.headroom_current_ars)}</span>
              </>
            )
          ) : (
            <>
              Sin elegir.{" "}
              <Link href="/settings" className="text-celeste underline-offset-4 hover:underline">
                Elegila en Ajustes
              </Link>
            </>
          )}
        </dd>
      </div>
      {recat.table_name && (
        <p className="text-xs text-muted-foreground">
          Con la tabla {recat.table_name} {recat.table_basis === "today" ? "vigente hoy" : "vigente al vencimiento"}.
        </p>
      )}
    </dl>
  );
}

export function RecategorizationPanel({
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
  const titleId = `${testId}-title`;
  return (
    <Panel data-testid={testId} aria-labelledby={titleId}>
      <WindowHeading totals={totals} id={titleId} />
      <p className="mt-4 text-2xl font-semibold tracking-tight">
        <Money ars={totals.locked_total_ars} />
      </p>
      <p className="mt-1 text-sm text-muted-foreground">{lockedCount(totals.locked_count)}</p>
      {recat.applies ? (
        <>
          {recat.annualized && (
            <p className="mt-3 text-sm">
              Anualizado ({recat.months_active} meses de actividad):{" "}
              <Money ars={recat.computed_total_ars} className="font-medium" />
            </p>
          )}
          <CategoryLines recat={recat} />
        </>
      ) : (
        <p className="mt-4 text-sm text-muted-foreground">{recat.reason}</p>
      )}
      <PendingLine totals={totals} />
      <CancelledLine totals={totals} />
      {activityStartMissing && (
        <p className="mt-3 text-xs text-muted-foreground">
          Si tenés menos de 12 meses de actividad, cargá el inicio de actividad en{" "}
          <Link href="/settings" className="text-celeste underline-offset-4 hover:underline">
            Ajustes
          </Link>{" "}
          para anualizar.
        </p>
      )}
    </Panel>
  );
}

type Category = UsageResponse["categories"][number];

/** Letters worth labeling on a narrow screen: yours, the projected one, the next one and K. */
function keyLetters(categories: Category[]): Set<string> {
  const letters = new Set<string>();
  categories.forEach((cat, index) => {
    if (cat.is_current || cat.is_projected) {
      letters.add(cat.category_letter);
    }
    if (cat.is_projected && categories[index + 1]) {
      letters.add(categories[index + 1].category_letter);
    }
  });
  const last = categories.at(-1);
  if (last) letters.add(last.category_letter);
  return letters;
}

/** The projected category with its neighbors (or yours, before anything is projected). */
function neighborhood(categories: Category[]): Category[] {
  let center = categories.findIndex((cat) => cat.is_projected);
  if (center < 0) center = categories.findIndex((cat) => cat.is_current);
  if (center < 0) center = 0;
  const start = Math.max(0, Math.min(center - 1, categories.length - 3));
  return categories.slice(start, start + 3);
}

/**
 * Where the recategorization in progress lands on the category table: one
 * scale from zero to K, a tick per category limit, and a marker for the
 * total (annualized when it applies). Replaces the 11-row table.
 */
export function CategoryLadder({ data }: { data: UsageResponse }) {
  const format = useMoneyFormatter();
  const categories = data.categories;
  const recat = data.recategorizations.current;
  const top = Number(categories.at(-1)?.limit_ars ?? 0);
  if (categories.length === 0 || top <= 0) {
    return null;
  }
  const position = recat.applies ? clampPercent((Number(recat.computed_total_ars) / top) * PERCENT) : null;
  const labeled = keyLetters(categories);
  // Keep the marker's label inside the panel near the edges
  const markerAlign =
    position === null ? "" : position > 75 ? "-translate-x-full" : position < 25 ? "" : "-translate-x-1/2";

  return (
    <Panel data-testid="category-ladder" aria-labelledby="ladder-title">
      <h2 id="ladder-title" className="text-base font-semibold">
        Escalera de categorías
      </h2>
      <p className="text-sm text-muted-foreground">
        El total de la recategorización en curso{recat.annualized ? " (anualizado)" : ""} frente al límite anual de cada
        categoría. Tabla {data.table.name}, vigente desde el {formatDate(data.table.valid_from)}.
      </p>

      <div className="relative mt-12 mb-8">
        {position !== null && (
          <div className="absolute bottom-full mb-3" style={{ left: `${position}%` }}>
            <div className={cn("text-xs font-medium whitespace-nowrap tabular-nums", markerAlign)}>
              {format(recat.computed_total_ars)}
            </div>
          </div>
        )}
        <div className="relative h-2 rounded-full bg-wash">
          {position !== null && (
            <div className="absolute inset-y-0 left-0 rounded-full bg-celeste" style={{ width: `${position}%` }} />
          )}
          {categories.map((cat) => {
            const left = (Number(cat.limit_ars) / top) * PERCENT;
            const emphasized = cat.is_current || cat.is_projected;
            return (
              <div key={cat.category_letter} className="absolute top-1/2" style={{ left: `${left}%` }}>
                <div
                  aria-hidden="true"
                  className={cn("h-4 w-px -translate-x-1/2 -translate-y-1/2", emphasized ? "bg-ink" : "bg-ink/25")}
                />
                <span
                  className={cn(
                    "absolute top-3 -translate-x-1/2 text-xs",
                    emphasized ? "font-semibold text-foreground" : "text-muted-foreground",
                    cat.is_current && "text-celeste",
                    !labeled.has(cat.category_letter) && "hidden sm:inline",
                  )}
                >
                  {cat.category_letter}
                </span>
              </div>
            );
          })}
          {position !== null && (
            <div
              aria-hidden="true"
              className="absolute top-1/2 h-6 w-[3px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-ink"
              style={{ left: `${position}%` }}
            />
          )}
        </div>
      </div>

      {!recat.applies && <p className="text-sm text-muted-foreground">{recat.reason}</p>}

      <ul className="divide-y border-y" aria-label="Categorías cercanas">
        {neighborhood(categories).map((cat) => (
          <li key={cat.category_letter} className="flex items-center gap-4 py-3" data-testid={`ladder-row-${cat.category_letter}`}>
            <span
              className={cn(
                "flex size-9 shrink-0 items-center justify-center rounded-md border text-base font-semibold",
                cat.is_current && "border-celeste bg-celeste-tint text-celeste",
                cat.is_projected && !cat.is_current && "border-ink",
              )}
            >
              {cat.category_letter}
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-sm tabular-nums">
                Hasta <Money ars={cat.limit_ars} className="font-medium" /> al año
                <PerMonth annual={cat.limit_ars} className="block text-xs text-muted-foreground" />
              </p>
              <p className="text-xs text-muted-foreground">
                {[cat.is_current && "Tu categoría", cat.is_projected && "Proyectada"].filter(Boolean).join(" y ") ||
                  (cat.fits === null ? "" : cat.fits ? "Tu total entra" : "Tu total la supera")}
              </p>
            </div>
          </li>
        ))}
      </ul>
      <Link
        href="/monotributo"
        className="mt-4 inline-block text-sm text-celeste underline-offset-4 hover:underline"
      >
        Ver la tabla completa
      </Link>
    </Panel>
  );
}
