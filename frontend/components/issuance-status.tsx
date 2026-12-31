import { cn } from "@/lib/utils";
import { DOCUMENT_NOUNS, type Issuance } from "@/lib/schemas/issuance";

type Tone = "neutral" | "attention" | "quiet";

const TONES: Record<Tone, string> = {
  neutral: "border-ink/15 bg-wash text-foreground",
  attention: "border-status-warning/30 bg-status-warning-tint text-status-warning",
  quiet: "border-rule bg-surface text-muted-foreground",
};

/** The state of an issuance in the user's words; the ones that ask for action stand out. */
type StatusFields = Pick<Issuance, "state" | "pdf_missing" | "resolution_note" | "verification">;

export function issuanceStatus(issuance: StatusFields): {
  label: string;
  tone: Tone;
} {
  switch (issuance.state) {
    case "authorized":
      if (issuance.pdf_missing) return { label: "Falta el PDF", tone: "attention" };
      // ARCA authorized it, but shows something else under that number: a person has to look
      if (issuance.verification?.outcome === "mismatch") return { label: "No coincide con ARCA", tone: "attention" };
      return { label: "Autorizada", tone: "neutral" };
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

/**
 * "Factura E 00004-00000001" or "Nota de crédito E 00004-00000001". On a
 * narrow screen the line breaks before the number, never inside it.
 */
export function IssuanceTitle({ issuance }: { issuance: Pick<Issuance, "document_kind" | "invoice_type" | "number_text"> }) {
  const noun = DOCUMENT_NOUNS[issuance.document_kind];
  return (
    <>
      {noun[0].toUpperCase()}
      {noun.slice(1)} {issuance.invoice_type} <span className="whitespace-nowrap">{issuance.number_text}</span>
    </>
  );
}

export function IssuanceStatus({ issuance }: { issuance: StatusFields }) {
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
