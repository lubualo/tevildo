"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Ban, ChevronLeft, CircleCheck, ExternalLink, Loader2, TriangleAlert } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { ErrorAlert } from "@/components/error-alert";
import { TestBadge } from "@/components/invoice-status";
import { IssuanceStatus, IssuanceTitle } from "@/components/issuance-status";
import { Page, Panel } from "@/components/page";
import { NETWORK_ERROR, apiErrorMessage, apiFetch, loadJson } from "@/lib/api";
import { formatArs, formatDate, formatDateTime, formatInCurrency, formatRate } from "@/lib/format";
import {
  DOCUMENT_NOUNS,
  MIN_NOTE_LENGTH,
  isTest,
  issuanceSchema,
  type Issuance,
} from "@/lib/schemas/issuance";
import { cn } from "@/lib/utils";

const LOAD_FAILED = "No se pudo cargar la emisión";
const MS_PER_SECOND = 1000;
const SECONDS_PER_MINUTE = 60;

type Loaded = { issuance: Issuance | null; error: string | null };

function parseIssuance(data: unknown, fallback: string): Loaded {
  const parsed = issuanceSchema.safeParse(data);
  return parsed.success ? { issuance: parsed.data, error: null } : { issuance: null, error: fallback };
}

async function requestIssuance(id: string): Promise<Loaded> {
  const result = await loadJson<unknown>(`/api/issuance/${encodeURIComponent(id)}`, LOAD_FAILED);
  return result.error ? { issuance: null, error: result.error } : parseIssuance(result.data, LOAD_FAILED);
}

/** One of the issuance's actions (resolve, dismiss, complete, verify): the answer is the issuance as it is now. */
async function postAction(id: string, action: string, fallback: string, body?: unknown): Promise<Loaded> {
  try {
    const response = await apiFetch(`/api/issuance/${encodeURIComponent(id)}/${action}`, {
      method: "POST",
      ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
    });
    if (!response.ok) return { issuance: null, error: await apiErrorMessage(response, fallback) };
    return parseIssuance(await response.json(), fallback);
  } catch {
    return { issuance: null, error: NETWORK_ERROR };
  }
}

/** Whole seconds left until `iso` (0 once it has passed), ticking while there are any. */
function useSecondsUntil(iso: string | null): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!iso) return;
    const timer = setInterval(() => setNow(Date.now()), MS_PER_SECOND);
    return () => clearInterval(timer);
  }, [iso]);
  return iso ? Math.max(0, Math.ceil((new Date(iso).getTime() - now) / MS_PER_SECOND)) : 0;
}

/** "factura" or "nota de crédito": both feminine, so the words around them stay the same. */
function noun(issuance: Issuance): string {
  return DOCUMENT_NOUNS[issuance.document_kind];
}

const TEXT_LINK = "font-medium text-celeste underline underline-offset-4 hover:text-foreground";

function countdown(seconds: number): string {
  return `${Math.floor(seconds / SECONDS_PER_MINUTE)}:${String(seconds % SECONDS_PER_MINUTE).padStart(2, "0")}`;
}

function Observations({ issuance }: { issuance: Issuance }) {
  if (issuance.observations.length === 0) return null;
  return (
    <div className="mt-5 border-t pt-4">
      <h3 className="text-sm font-medium">Observaciones de ARCA</h3>
      <ul className="mt-2 space-y-1.5 text-sm text-muted-foreground">
        {issuance.observations.map((observation) => (
          <li key={`${observation.code}-${observation.message}`} className="break-words">
            <span className="tabular-nums">{observation.code}:</span> {observation.message}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Outcome({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <Panel aria-labelledby="outcome-title">
      <h2 id="outcome-title" className="text-lg font-semibold">
        {title}
      </h2>
      {children}
    </Panel>
  );
}

/** Starting over is a person's decision, through the preview again: nothing is resent from here. */
function IssueAgain({ issuance }: { issuance: Issuance }) {
  const href = issuance.cancels
    ? `/invoices/issuances/${issuance.cancels.issuance_id}/cancel`
    : issuance.template_id
      ? `/invoices/issue?template=${issuance.template_id}`
      : "/invoices/issue";
  return (
    <Button asChild variant="outline" className="mt-5">
      <Link href={href}>Emitir de nuevo</Link>
    </Button>
  );
}

/** A credit note names its invoice; an invoice names the credit note that cancels it, or offers to cancel. */
function Cancellation({ issuance }: { issuance: Issuance }) {
  const { cancels, credit_note: creditNote } = issuance;
  if (cancels) {
    const invoice = `Factura ${issuance.invoice_type} ${cancels.number_text}`;
    return (
      <p className="mt-4 max-w-[62ch] text-sm" data-testid="cancellation">
        {issuance.state === "authorized" ? "Anula la " : "Es para anular la "}
        <Link href={`/invoices/issuances/${cancels.issuance_id}`} className={cn(TEXT_LINK, "tabular-nums")}>
          {invoice}
        </Link>{" "}
        del {formatDate(cancels.issue_date)}
        {issuance.state === "authorized"
          ? ": esa factura deja de sumar en los períodos que incluyen también esta nota de crédito."
          : issuance.unresolved
            ? ". Esa factura sigue vigente hasta saber qué pasó con esta nota de crédito."
            : ". Esa factura sigue vigente."}
      </p>
    );
  }
  if (creditNote) {
    const link = (
      <Link href={`/invoices/issuances/${creditNote.issuance_id}`} className={cn(TEXT_LINK, "tabular-nums")}>
        nota de crédito {creditNote.number_text}
      </Link>
    );
    return (
      <p className="mt-6 flex max-w-[62ch] items-start gap-2 border-t pt-4 text-sm" data-testid="cancellation">
        <Ban className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>
          {creditNote.state === "authorized" ? (
            <>
              <span className="font-medium">Anulada</span> por la {link}.
            </>
          ) : (
            <>Tiene la {link} sin resolver: hasta saber qué pasó con ella, la factura sigue vigente.</>
          )}
        </span>
      </p>
    );
  }
  if (!issuance.cancellable) return null;
  return (
    <div className="mt-6 flex flex-wrap items-center justify-between gap-x-4 gap-y-3 border-t pt-4" data-testid="cancellation">
      <p className="max-w-[46ch] text-sm text-muted-foreground">
        Una factura emitida no se edita ni se borra: se anula con una nota de crédito por el total.
      </p>
      <Button asChild variant="outline" size="sm">
        <Link href={`/invoices/issuances/${issuance.id}/cancel`}>Anular con nota de crédito</Link>
      </Button>
    </div>
  );
}

function VerifyButton({ busy, onVerify, again }: { busy: boolean; onVerify: () => void; again: boolean }) {
  return (
    <Button type="button" variant="outline" size="sm" onClick={onVerify} disabled={busy}>
      {busy && <Loader2 className="animate-spin" aria-hidden="true" />}
      {busy ? "Consultando a ARCA…" : again ? "Verificar de nuevo" : "Verificar en ARCA"}
    </Button>
  );
}

/**
 * Whether ARCA, asked to show the authorized invoice back, has what Tevildo
 * sent. Reading it never changes the invoice; a difference is for a person.
 */
/** ARCA was asked again later and didn't answer: what it showed the last time still stands. */
function UnansweredRetry({ at, className }: { at: string | null; className?: string }) {
  if (at === null) return null;
  return (
    <p className={cn("max-w-[62ch] text-sm text-muted-foreground", className)} data-testid="unanswered-retry">
      Se la volviste a pedir a ARCA el {formatDateTime(at)} y no respondió. Sigue valiendo lo que mostró la última
      vez.
    </p>
  );
}

function Verification({ issuance, busy, onVerify }: { issuance: Issuance; busy: boolean; onVerify: () => void }) {
  const check = issuance.verification;
  if (check === null) {
    return (
      <div className="mt-6 border-t pt-4" data-testid="verification">
        <p className="text-sm font-medium">Sin verificar en ARCA</p>
        <p className="mt-1 mb-3 max-w-[62ch] text-sm text-muted-foreground">
          Todavía no se le pidió a ARCA que muestre esta {noun(issuance)} para compararla con la que enviaste.
        </p>
        <VerifyButton busy={busy} onVerify={onVerify} again={false} />
      </div>
    );
  }
  if (check.outcome === "verified") {
    return (
      <div className="mt-6 border-t pt-4" data-testid="verification">
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <p className="flex items-start gap-2 text-sm">
            <CircleCheck className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <span>
              <span className="font-medium">Verificada en ARCA</span>
              <span className="text-muted-foreground">
                {" "}
                el {formatDateTime(check.checked_at)}: tiene la misma {noun(issuance)} que enviaste.
              </span>
            </span>
          </p>
          <VerifyButton busy={busy} onVerify={onVerify} again />
        </div>
        <UnansweredRetry at={check.retry_failed_at} className="mt-2" />
      </div>
    );
  }
  if (check.outcome === "failed") {
    return (
      <div className="mt-6 border-t pt-4" data-testid="verification">
        <p className="text-sm font-medium">No se pudo verificar en ARCA</p>
        <p className="mt-1 mb-3 max-w-[62ch] text-sm text-muted-foreground">
          ARCA no respondió cuando se le pidió la {noun(issuance)} para compararla (
          {formatDateTime(check.checked_at)}). La {noun(issuance)} vale igual: ya la autorizó. Podés pedírsela de
          nuevo cuando quieras.
        </p>
        <VerifyButton busy={busy} onVerify={onVerify} again />
      </div>
    );
  }
  return (
    <div
      className="mt-6 rounded-md border border-status-warning/30 bg-status-warning-tint p-4"
      role="alert"
      data-testid="verification"
    >
      <p className="flex items-start gap-2 text-sm font-medium text-status-warning">
        <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        {check.found ? "ARCA tiene datos distintos de los que enviaste" : `ARCA no muestra esta ${noun(issuance)}`}
      </p>
      <p className="mt-1 max-w-[62ch] text-sm">
        {check.found
          ? `La ${noun(issuance)} está autorizada, pero lo que ARCA guarda no coincide con lo que Tevildo envió. Nada cambió acá: revisala en ARCA antes de usarla.`
          : "ARCA la autorizó, pero al pedírsela no la encontró. Nada cambió acá: revisala en ARCA antes de usarla."}{" "}
        Consultado el {formatDateTime(check.checked_at)}.
      </p>
      {check.differences.length > 0 && (
        <div className="mt-3 overflow-hidden rounded-md border bg-surface">
          <table className="w-full table-fixed text-[13px] sm:text-sm">
            <thead>
              <tr className="border-b bg-wash text-left text-[13px] text-muted-foreground">
                <th scope="col" className="w-[28%] px-2 py-2 font-medium sm:px-3">
                  Dato
                </th>
                <th scope="col" className="px-2 py-2 font-medium sm:px-3">
                  Lo que enviaste
                </th>
                <th scope="col" className="px-2 py-2 font-medium sm:px-3">
                  Lo que tiene ARCA
                </th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {check.differences.map((difference) => (
                <tr key={difference.field}>
                  <th scope="row" className="px-2 py-2 text-left font-normal text-muted-foreground sm:px-3">
                    {COMPARED_LABELS[difference.field] ?? difference.field}
                  </th>
                  <td className="px-2 py-2 break-words tabular-nums sm:px-3">{compared(difference.sent)}</td>
                  <td className="px-2 py-2 font-medium break-words text-status-warning tabular-nums sm:px-3">
                    {compared(difference.found)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <UnansweredRetry at={check.retry_failed_at} className="mt-3 text-foreground" />
      <div className="mt-3">
        <VerifyButton busy={busy} onVerify={onVerify} again />
      </div>
    </div>
  );
}

function Authorized({
  issuance,
  busy,
  onComplete,
  onVerify,
}: {
  issuance: Issuance;
  busy: boolean;
  onComplete: () => void;
  onVerify: () => void;
}) {
  return (
    <Outcome
      title={
        issuance.pdf_missing
          ? `ARCA la autorizó, pero falta guardar la ${noun(issuance)}`
          : `ARCA autorizó la ${noun(issuance)}`
      }
    >
      <dl className="mt-4 flex flex-wrap gap-x-10 gap-y-4">
        <div>
          <dt className="text-[13px] text-muted-foreground">CAE</dt>
          <dd className="mt-0.5 text-xl font-semibold break-all tabular-nums">{issuance.cae}</dd>
        </div>
        {issuance.cae_due_date && (
          <div>
            <dt className="text-[13px] text-muted-foreground">Vencimiento del CAE</dt>
            <dd className="mt-0.5 text-xl font-semibold tabular-nums">{formatDate(issuance.cae_due_date)}</dd>
          </div>
        )}
      </dl>
      {issuance.pdf_missing ? (
        <>
          <p className="mt-4 max-w-[62ch] text-sm text-muted-foreground">
            {issuance.cancels
              ? "La nota de crédito existe en ARCA con ese CAE. Lo que falló fue guardar su PDF y marcar la factura como anulada: completalo acá, sin volver a pedirle nada a ARCA."
              : "La factura existe en ARCA con ese CAE. Lo que falló fue guardar su PDF y sumarla a tus facturas: completalo acá, sin volver a pedirle nada a ARCA."}
          </p>
          <Button type="button" className="mt-5" onClick={onComplete} disabled={busy}>
            {busy && <Loader2 className="animate-spin" aria-hidden="true" />}
            {busy ? "Completando…" : "Completar"}
          </Button>
        </>
      ) : (
        issuance.invoice_id && (
          <div className="mt-5 flex flex-wrap gap-2">
            <Button asChild>
              <Link href={`/invoices/${issuance.invoice_id}`}>Ver la {noun(issuance)}</Link>
            </Button>
            <Button asChild variant="outline">
              <a href={`/api/invoices/${issuance.invoice_id}/pdf`} target="_blank" rel="noopener noreferrer">
                <ExternalLink aria-hidden="true" />
                Abrir el PDF
              </a>
            </Button>
          </div>
        )
      )}
      {issuance.cancels && <Cancellation issuance={issuance} />}
      <Observations issuance={issuance} />
      <Verification issuance={issuance} busy={busy} onVerify={onVerify} />
      {!issuance.cancels && <Cancellation issuance={issuance} />}
    </Outcome>
  );
}

function Rejected({ issuance }: { issuance: Issuance }) {
  return (
    <Outcome title={`ARCA rechazó la ${noun(issuance)}`}>
      <p className="mt-3 max-w-[62ch] text-sm break-words">
        {issuance.error_message ?? "ARCA no dijo por qué."}
        {issuance.error_code && <span className="text-muted-foreground tabular-nums"> (código {issuance.error_code})</span>}
      </p>
      <p className="mt-2 max-w-[62ch] text-sm text-muted-foreground">
        No se emitió nada: el número {issuance.number_text} quedó libre.
      </p>
      <Cancellation issuance={issuance} />
      <Observations issuance={issuance} />
      <IssueAgain issuance={issuance} />
    </Outcome>
  );
}

function NotIssued({ issuance }: { issuance: Issuance }) {
  return (
    <Outcome title={`La ${noun(issuance)} no se emitió`}>
      <p className="mt-3 max-w-[62ch] text-sm break-words">
        {issuance.error_message ?? `El número ${issuance.number_text} quedó libre.`}
      </p>
      <Cancellation issuance={issuance} />
      {issuance.resolution_note && (
        <p className="mt-3 max-w-[62ch] border-l-2 border-rule pl-3 text-sm break-words text-muted-foreground">
          Tu nota al descartarla: {issuance.resolution_note}
        </p>
      )}
      <IssueAgain issuance={issuance} />
    </Outcome>
  );
}

function Unknown({ issuance, busy, onResolve }: { issuance: Issuance; busy: boolean; onResolve: () => void }) {
  const seconds = useSecondsUntil(issuance.resolve_after);
  return (
    <Outcome title="No sabemos si ARCA la autorizó">
      <p className="mt-3 max-w-[62ch] text-sm">
        El pedido salió, pero la respuesta no llegó. Preguntale a ARCA: si la autorizó, se guarda con su CAE; si no,
        el número queda libre.
      </p>
      {issuance.error_message && (
        <p className="mt-2 max-w-[62ch] text-sm break-words text-muted-foreground">Qué pasó: {issuance.error_message}</p>
      )}
      <p className="mt-2 max-w-[62ch] text-sm font-medium">
        Mientras tanto no emitas esta {noun(issuance)} desde la página de ARCA: podría quedar duplicada.
      </p>
      <Cancellation issuance={issuance} />
      <div className="mt-5 flex flex-wrap items-center gap-x-4 gap-y-2">
        <Button type="button" onClick={onResolve} disabled={busy || seconds > 0}>
          {busy && <Loader2 className="animate-spin" aria-hidden="true" />}
          {busy ? "Consultando a ARCA…" : "Consultar a ARCA"}
        </Button>
        {seconds > 0 && (
          <p className="text-[13px] text-muted-foreground tabular-nums" role="timer">
            Disponible en {countdown(seconds)}: ARCA puede estar procesándola todavía.
          </p>
        )}
      </div>
    </Outcome>
  );
}

const COMPARED_LABELS: Record<string, string> = {
  request_id: "Id del pedido",
  issue_date: "Fecha",
  total: "Total",
  currency: "Moneda",
  rate: "Cotización",
  doc_type: "Tipo de documento",
  doc_number: "Documento",
  service_from: "Período desde",
  service_to: "Período hasta",
  result: "Resultado",
  invoice_type: "Tipo de comprobante (código)",
  point_of_sale: "Punto de venta",
  number: "Número",
  client_name: "Cliente",
  client_tax_id: "ID impositivo",
  country: "País (código de ARCA)",
  cae: "CAE",
  cancels: "Comprobante que anula (tipo-punto de venta-número)",
};

/** ARCA's codes in the compared fields, in words (the code stays visible). */
const COMPARED_CODES: Record<string, string> = {
  A: "Aprobada (A)",
  R: "Rechazada (R)",
  DOL: "Dólares (DOL)",
  PES: "Pesos (PES)",
};

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function compared(value: string | undefined): string {
  if (value === undefined || value === "") return "—";
  return ISO_DATE.test(value) ? formatDate(value) : (COMPARED_CODES[value] ?? value);
}

function Comparison({ conflict, noun: name }: { conflict: NonNullable<Issuance["conflict"]>; noun: string }) {
  const { sent, found } = conflict;
  if (found === null) {
    return (
      <p className="mt-3 max-w-[62ch] text-sm">
        ARCA ya usó ese número (el último autorizado es el {conflict.last_number}), pero no tiene una {name} con él
        para mostrar.
      </p>
    );
  }
  return (
    <div className="mt-4 overflow-hidden rounded-md border">
      <table className="w-full table-fixed text-[13px] sm:text-sm">
        <thead>
          <tr className="border-b bg-wash text-left text-[13px] text-muted-foreground">
            <th scope="col" className="w-[28%] px-2 py-2 font-medium sm:px-3">
              Dato
            </th>
            <th scope="col" className="px-2 py-2 font-medium sm:px-3">
              Lo que enviaste
            </th>
            <th scope="col" className="px-2 py-2 font-medium sm:px-3">
              Lo que tiene ARCA
            </th>
          </tr>
        </thead>
        <tbody className="divide-y">
          {Object.keys(sent).map((field) => {
            const differs = sent[field] !== found[field];
            return (
              <tr key={field} className={cn(differs && "bg-status-warning-tint")}>
                <th scope="row" className="px-2 py-2 text-left font-normal text-muted-foreground sm:px-3">
                  {COMPARED_LABELS[field] ?? field}
                </th>
                <td className="px-2 py-2 break-words tabular-nums sm:px-3">{compared(sent[field])}</td>
                <td className={cn("px-2 py-2 break-words tabular-nums sm:px-3", differs && "font-medium text-status-warning")}>
                  {compared(found[field])}
                  {differs && <span className="sr-only"> (distinto)</span>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function DismissDialog({
  issuance,
  open,
  busy,
  error,
  onOpenChange,
  onDismiss,
}: {
  issuance: Issuance;
  open: boolean;
  busy: boolean;
  error: string | null;
  onOpenChange: (open: boolean) => void;
  onDismiss: (note: string) => void;
}) {
  const [note, setNote] = useState("");
  const [tooShort, setTooShort] = useState(false);

  const submit = () => {
    const text = note.trim();
    if (text.length < MIN_NOTE_LENGTH) {
      setTooShort(true);
      return;
    }
    onDismiss(text);
  };

  return (
    <AlertDialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <AlertDialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <AlertDialogHeader>
          <AlertDialogTitle>¿Descartar esta emisión?</AlertDialogTitle>
          <AlertDialogDescription>
            Hacelo solo si confirmaste que lo que ARCA tiene con el número {issuance.number_text} no es esta{" "}
            {noun(issuance)}.
            La emisión queda como no emitida, el punto de venta se libera para emitir de nuevo y tu nota queda
            guardada. No se le envía nada a ARCA.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="dismiss-note">Por qué la descartás</Label>
          <Textarea
            id="dismiss-note"
            value={note}
            onChange={(event) => {
              setNote(event.target.value);
              setTooShort(false);
            }}
            rows={3}
            disabled={busy}
            aria-invalid={tooShort}
            aria-describedby="dismiss-note-hint"
          />
          <p id="dismiss-note-hint" className={cn("text-[13px]", tooShort ? "text-destructive" : "text-muted-foreground")}>
            {tooShort
              ? `Explicá por qué la descartás (al menos ${MIN_NOTE_LENGTH} caracteres).`
              : "Por ejemplo, qué viste en la página de ARCA."}
          </p>
        </div>
        <ErrorAlert message={error} />
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>Cancelar</AlertDialogCancel>
          <Button type="button" variant="destructive" onClick={submit} disabled={busy}>
            {busy && <Loader2 className="animate-spin" aria-hidden="true" />}
            {busy ? "Descartando…" : "Descartar emisión"}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function Conflict({
  issuance,
  busy,
  onResolve,
  onAskDismiss,
}: {
  issuance: Issuance;
  busy: boolean;
  onResolve: () => void;
  onAskDismiss: () => void;
}) {
  const seconds = useSecondsUntil(issuance.resolve_after);
  return (
    <Outcome title="ARCA tiene otra cosa con este número">
      <p className="mt-3 max-w-[62ch] text-sm break-words">
        {issuance.error_message ?? "Lo que ARCA tiene con ese número no coincide con lo que enviaste."}
      </p>
      {issuance.conflict && (
        <>
          <Comparison conflict={issuance.conflict} noun={noun(issuance)} />
          <p className="mt-2 text-[13px] text-muted-foreground">
            Consultado el {formatDateTime(issuance.conflict.asked_at)}.
          </p>
        </>
      )}
      <p className="mt-4 max-w-[62ch] text-sm text-muted-foreground">
        Mientras siga así no se puede emitir otra {noun(issuance)} {issuance.invoice_type} en el punto de venta{" "}
        {issuance.point_of_sale}. Si ya lo revisaste en la página de ARCA y esa {noun(issuance)} no es la tuya,
        descartala.
      </p>
      <Cancellation issuance={issuance} />
      <div className="mt-5 flex flex-wrap gap-2">
        <Button type="button" onClick={onResolve} disabled={busy || seconds > 0}>
          {busy && <Loader2 className="animate-spin" aria-hidden="true" />}
          {busy ? "Consultando a ARCA…" : "Volver a consultar"}
        </Button>
        <Button type="button" variant="outline" onClick={onAskDismiss} disabled={busy}>
          Descartar
        </Button>
      </div>
    </Outcome>
  );
}

function SentSummary({ issuance }: { issuance: Issuance }) {
  const rows: [string, string][] = [
    ...(issuance.cancels
      ? ([["Anula", `Factura ${issuance.invoice_type} ${issuance.cancels.number_text}`]] as [string, string][])
      : []),
    ["Cliente", issuance.client_name],
    ["Fecha", formatDate(issuance.issue_date)],
    ["Punto de venta", String(issuance.point_of_sale)],
    ["Total", formatInCurrency(issuance.total, issuance.currency)],
    ...(issuance.currency !== "ARS"
      ? ([
          [issuance.cancels ? "Cotización de la factura" : "Cotización de ARCA", formatRate(issuance.rate)],
          ["Total en pesos", formatArs(issuance.total_ars)],
        ] as [string, string][])
      : []),
    ["Enviada", issuance.sent_at ? formatDateTime(issuance.sent_at) : "No se envió"],
    ...(issuance.resolved_at ? ([["Resuelta", formatDateTime(issuance.resolved_at)]] as [string, string][]) : []),
  ];
  return (
    <Panel aria-labelledby="sent-title">
      <h2 id="sent-title" className="text-base font-semibold">
        Lo que se envió
      </h2>
      <dl className="mt-3 flex flex-col gap-1.5 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="shrink-0 text-muted-foreground">{label}</dt>
            <dd className="min-w-0 text-right break-words tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
    </Panel>
  );
}

function resolvedToast(issuance: Issuance): string | null {
  if (issuance.state === "authorized") return `ARCA autorizó la ${noun(issuance)}`;
  if (issuance.state === "not_issued") return `ARCA no tiene la ${noun(issuance)}: el número quedó libre`;
  return null;
}

export default function IssuancePage() {
  const id = useParams().id as string;
  const [issuance, setIssuance] = useState<Issuance | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [dismissing, setDismissing] = useState(false);
  const [dismissError, setDismissError] = useState<string | null>(null);

  const applyLoad = (loaded: Loaded) => {
    setIssuance(loaded.issuance);
    setLoadError(loaded.error);
    setLoading(false);
  };

  useEffect(() => {
    requestIssuance(id).then(applyLoad);
  }, [id]);

  const retry = async () => {
    setLoading(true);
    applyLoad(await requestIssuance(id));
  };

  /** Runs one action; on success the page shows the issuance as it is now. */
  const run = async (action: string, fallback: string, body?: unknown): Promise<Loaded> => {
    setBusy(true);
    setActionError(null);
    const result = await postAction(id, action, fallback, body);
    setBusy(false);
    if (result.issuance) setIssuance(result.issuance);
    return result;
  };

  const handleResolve = async () => {
    const result = await run("resolve", "No se pudo consultar a ARCA");
    if (result.error) setActionError(result.error);
    const message = result.issuance && resolvedToast(result.issuance);
    if (message) toast(message);
  };

  const handleComplete = async () => {
    const result = await run("complete", "No se pudo completar la emisión");
    if (result.error) setActionError(result.error);
    else toast(result.issuance?.cancels ? "Nota de crédito guardada" : "Factura guardada");
  };

  const handleVerify = async () => {
    const result = await run("verify", "No se pudo verificar en ARCA");
    if (result.error) setActionError(result.error);
    const outcome = result.issuance?.verification?.outcome;
    if (outcome === "verified") toast("Verificada en ARCA");
    if (outcome === "failed") toast("ARCA no respondió: no se pudo verificar");
  };

  const handleDismiss = async (note: string) => {
    setDismissError(null);
    const result = await run("dismiss", "No se pudo descartar la emisión", { note });
    if (result.error) {
      setDismissError(result.error);
      return;
    }
    setDismissing(false);
    toast("Emisión descartada");
  };

  if (loading) {
    return (
      <Page className="max-w-5xl">
        <Skeleton className="mb-6 h-10 w-72 max-w-full" />
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
          <Skeleton className="h-64" />
          <Skeleton className="h-56" />
        </div>
      </Page>
    );
  }

  if (!issuance) {
    return (
      <Page className="max-w-5xl">
        <ErrorAlert message={loadError ?? "No existe esa emisión."} onRetry={retry} />
        <Button asChild variant="outline" className="mt-4">
          <Link href="/invoices/issuances">Volver a Emisiones</Link>
        </Button>
      </Page>
    );
  }

  return (
    <Page className="max-w-5xl">
      <Link
        href="/invoices/issuances"
        className="mb-3 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="size-4" aria-hidden="true" />
        Emisiones
      </Link>
      <div className="mb-6">
        <h1 className="text-[1.75rem] leading-tight font-semibold tracking-tight tabular-nums">
          <IssuanceTitle issuance={issuance} />
        </h1>
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          <IssuanceStatus issuance={issuance} />
          {isTest(issuance.environment) && <TestBadge issued={issuance.state === "authorized"} />}
        </div>
      </div>

      {actionError && (
        <div className="mb-4">
          <ErrorAlert message={actionError} />
        </div>
      )}

      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="min-w-0" aria-live="polite">
          {issuance.state === "authorized" && (
            <Authorized issuance={issuance} busy={busy} onComplete={handleComplete} onVerify={handleVerify} />
          )}
          {issuance.state === "rejected" && <Rejected issuance={issuance} />}
          {issuance.state === "not_issued" && <NotIssued issuance={issuance} />}
          {(issuance.state === "unknown" || issuance.state === "pending") && (
            <Unknown issuance={issuance} busy={busy} onResolve={handleResolve} />
          )}
          {issuance.state === "conflict" && (
            <Conflict
              issuance={issuance}
              busy={busy}
              onResolve={handleResolve}
              onAskDismiss={() => {
                setDismissError(null);
                setDismissing(true);
              }}
            />
          )}
        </div>
        <SentSummary issuance={issuance} />
      </div>

      {issuance.state === "conflict" && (
        <DismissDialog
          issuance={issuance}
          open={dismissing}
          busy={busy}
          error={dismissError}
          onOpenChange={setDismissing}
          onDismiss={handleDismiss}
        />
      )}
    </Page>
  );
}
