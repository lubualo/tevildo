import { cn } from "@/lib/utils";
import { type Issuance } from "@/lib/schemas/issuance";

type Tone = "neutral" | "attention" | "quiet";

const TONES: Record<Tone, string> = {
  neutral: "border-ink/15 bg-wash text-foreground",
  attention: "border-status-warning/30 bg-status-warning-tint text-status-warning",
  quiet: "border-rule bg-surface text-muted-foreground",
};

/** The state of an issuance in the user's words; the ones that ask for action stand out. */
export function issuanceStatus(issuance: Pick<Issuance, "state" | "pdf_missing" | "resolution_note">): {
  label: string;
  tone: Tone;
} {
  switch (issuance.state) {
    case "authorized":
      return issuance.pdf_missing ? { label: "Falta el PDF", tone: "attention" } : { label: "Autorizada", tone: "neutral" };
    case "rejected":
      return { label: "Rechazada", tone: "quiet" };
    case "not_issued":
      return { label: issuance.resolution_note ? "Descartada" : "No emitida", tone: "quiet" };
    case "conflict":
      return { label: "Conflicto", tone: "attention" };
    case "pending":
    case "unknown":
      return { label: "Sin respuesta", tone: "attention" };
  }
}

export function IssuanceStatus({ issuance }: { issuance: Pick<Issuance, "state" | "pdf_missing" | "resolution_note"> }) {
  const { label, tone } = issuanceStatus(issuance);
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium whitespace-nowrap",
        TONES[tone],
      )}
    >
      {label}
    </span>
  );
}
