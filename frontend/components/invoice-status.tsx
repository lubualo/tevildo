import { Lock } from "lucide-react";
import { cn } from "@/lib/utils";

const STATUS_LABELS: Record<string, string> = {
  UPLOADED: "Subida",
  PARSED: "Leída",
  NEEDS_REVIEW: "Revisar",
};

const BADGE = "inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium whitespace-nowrap";

/** Marks what was issued in ARCA's test environment: it has no fiscal value. */
export function TestBadge({ className }: { className?: string }) {
  return (
    <span
      className={cn(BADGE, "border-dashed border-ink/35 bg-transparent text-muted-foreground", className)}
      title="Emitida en ARCA de prueba, sin validez fiscal"
    >
      Prueba
    </span>
  );
}

/**
 * Where an invoice stands. Locked wins over the parsing status: a locked
 * invoice is a final record ("Emitida" when the app issued it through ARCA,
 * "Bloqueada" when it was uploaded). "Revisar" is the only one that asks for
 * action. `test` adds the "Prueba" badge of ARCA's test environment.
 */
export function InvoiceStatus({ status, locked, test = false }: { status: string; locked: boolean; test?: boolean }) {
  if (locked) {
    return (
      <span className="inline-flex flex-wrap items-center gap-1.5">
        <span className={cn(BADGE, "gap-1 border-ink/15 bg-wash")}>
          <Lock className="size-3" aria-hidden="true" />
          {status === "ISSUED" ? "Emitida" : "Bloqueada"}
        </span>
        {test && <TestBadge />}
      </span>
    );
  }
  return (
    <span
      className={cn(
        BADGE,
        status === "NEEDS_REVIEW"
          ? "border-status-warning/30 bg-status-warning-tint text-status-warning"
          : "border-rule bg-surface text-muted-foreground",
      )}
    >
      {STATUS_LABELS[status] ?? status}
    </span>
  );
}
