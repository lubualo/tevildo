import { Lock } from "lucide-react";
import { cn } from "@/lib/utils";

const STATUS_LABELS: Record<string, string> = {
  UPLOADED: "Subida",
  PARSED: "Leída",
  NEEDS_REVIEW: "Revisar",
};

/**
 * Where an invoice stands. Locked wins over the parsing status: a locked
 * invoice is a final record. "Revisar" is the only one that asks for action.
 */
export function InvoiceStatus({ status, locked }: { status: string; locked: boolean }) {
  if (locked) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-ink/15 bg-wash px-2 py-0.5 text-xs font-medium whitespace-nowrap">
        <Lock className="size-3" aria-hidden="true" />
        Bloqueada
      </span>
    );
  }
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium whitespace-nowrap",
        status === "NEEDS_REVIEW"
          ? "border-status-warning/30 bg-status-warning-tint text-status-warning"
          : "border-rule bg-surface text-muted-foreground",
      )}
    >
      {STATUS_LABELS[status] ?? status}
    </span>
  );
}
