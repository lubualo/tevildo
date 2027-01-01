"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { FileText, Send, TriangleAlert } from "lucide-react";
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
import { isCancelled, isCreditNote, type Invoice } from "@/lib/schemas/invoice";
import { type LoadResult, loadJson } from "@/lib/api";
import { DOCUMENT_NOUNS, documentTitle, issuanceListSchema, type Issuance } from "@/lib/schemas/issuance";
import { formatArs, formatDate, formatInCurrency } from "@/lib/format";
import { ErrorAlert } from "@/components/error-alert";
import { InvoiceStatus } from "@/components/invoice-status";
import { Page, PageHeader } from "@/components/page";
import { UploadInvoiceButton } from "@/components/upload-invoice";
import { cn } from "@/lib/utils";

interface InvoiceListResponse {
  invoices: Invoice[];
  total: number;
  skip: number;
  limit: number;
}

const requestInvoices = () => loadJson<InvoiceListResponse>("/api/invoices", "No se pudieron cargar las facturas");

const TEST_ENVIRONMENT = "homologacion";
const LINK = "font-medium text-celeste underline-offset-4 hover:text-foreground hover:underline";

/**
 * The issuances that wait for the user (no answer, conflict, missing PDF).
 * The banner is an extra: when this can't be loaded, the page works without it.
 */
async function requestOpenIssuances(): Promise<Issuance[]> {
  const result = await loadJson<unknown>("/api/issuance", "");
  const parsed = result.error ? null : issuanceListSchema.safeParse(result.data);
  return parsed?.success ? parsed.data.filter((issuance) => issuance.unresolved || issuance.pdf_missing) : [];
}

/** What waits, and what it stops: a missing PDF stops nothing, and each kind of document is numbered apart. */
function openIssuancesText(issuances: Issuance[]): string {
  const [first] = issuances;
  if (issuances.length > 1) {
    const blocks = issuances.some((issuance) => issuance.unresolved);
    return `Hay ${issuances.length} emisiones sin terminar.${blocks ? " Mientras haya una sin respuesta, no se puede emitir otra igual en su punto de venta." : ""}`;
  }
  const title = documentTitle(first);
  if (!first.unresolved) return `ARCA autorizó la ${title}, pero falta guardar su PDF.`;
  const next = `${DOCUMENT_NOUNS[first.document_kind]} ${first.invoice_type}`;
  return `La emisión de la ${title} quedó sin resolver. Hasta resolverla no se puede emitir otra ${next} en ese punto de venta.`;
}

function OpenIssuancesBanner({ issuances }: { issuances: Issuance[] }) {
  if (issuances.length === 0) return null;
  const [first] = issuances;
  return (
    <div
      role="status"
      className="mb-4 flex items-start gap-3 rounded-md border border-status-warning/30 bg-status-warning-tint px-4 py-3 text-sm text-status-warning"
    >
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <p className="min-w-0">
        {openIssuancesText(issuances)}{" "}
        <Link
          href={issuances.length === 1 ? `/invoices/issuances/${first.id}` : "/invoices/issuances"}
          className="font-medium underline underline-offset-4"
        >
          {issuances.length > 1 ? "Ver Emisiones" : first.unresolved ? "Resolverla" : "Completarla"}
        </Link>
      </p>
    </div>
  );
}

function invoiceStatus(invoice: Invoice) {
  return (
    <InvoiceStatus
      status={invoice.status}
      locked={invoice.locked_at !== null}
      test={invoice.arca_environment === TEST_ENVIRONMENT}
      cancelled={isCancelled(invoice)}
    />
  );
}

/** Under the number of a credit note: what it is and which invoice it cancels. */
function CreditNoteLine({ invoice }: { invoice: Invoice }) {
  if (!isCreditNote(invoice)) return null;
  return (
    <span className="block text-xs font-normal text-muted-foreground">
      Nota de crédito{invoice.cancels?.invoice_number ? `, anula ${invoice.cancels.invoice_number}` : " sin factura"}
    </span>
  );
}

function TotalCell({ invoice }: { invoice: Invoice }) {
  const foreign = invoice.currency && invoice.currency !== "ARS" && invoice.total_original !== null;
  // Neither a cancelled invoice nor a credit note adds to the totals
  const counts = !isCancelled(invoice) && !isCreditNote(invoice);
  return (
    <>
      <span className={cn("tabular-nums", !counts && "text-muted-foreground", isCancelled(invoice) && "line-through")}>
        {invoice.total_ars !== null ? formatArs(invoice.total_ars) : "—"}
      </span>
      {foreign && (
        <span className="block text-xs text-muted-foreground tabular-nums">
          {formatInCurrency(invoice.total_original as number, invoice.currency as string)}
        </span>
      )}
    </>
  );
}

function EmptyState() {
  return (
    <div className="flex flex-col items-start gap-4 rounded-panel border border-dashed bg-surface p-8 sm:items-center sm:text-center">
      <FileText className="size-6 text-muted-foreground" aria-hidden="true" />
      <div>
        <p className="font-medium">Todavía no hay facturas</p>
        <p className="text-sm text-muted-foreground">Subí el PDF de una factura que ya hiciste, o emití una desde acá.</p>
      </div>
      <UploadInvoiceButton />
    </div>
  );
}

/** Phones: one compact row per invoice, the whole row is the link. */
function InvoiceList({ invoices }: { invoices: Invoice[] }) {
  return (
    <ul className="divide-y rounded-panel border bg-surface md:hidden">
      {invoices.map((invoice) => (
        <li key={invoice.id}>
          <Link
            href={`/invoices/${invoice.id}`}
            className="flex items-start justify-between gap-3 px-4 py-3 focus-visible:bg-wash focus-visible:outline-none active:bg-wash"
          >
            <div className="min-w-0">
              <p className="truncate text-sm font-medium tabular-nums">{invoice.invoice_number || "Sin número"}</p>
              <CreditNoteLine invoice={invoice} />
              <p className="truncate text-sm text-muted-foreground">{invoice.client_name || "Sin cliente"}</p>
              <p className="mt-1 text-xs text-muted-foreground tabular-nums">
                {invoice.issue_date ? formatDate(invoice.issue_date) : "Sin fecha"}
              </p>
            </div>
            <div className="flex shrink-0 flex-col items-end gap-1.5 text-right text-sm">
              <div>
                <TotalCell invoice={invoice} />
              </div>
              {invoiceStatus(invoice)}
            </div>
          </Link>
        </li>
      ))}
    </ul>
  );
}

/** From md up: a table; rows open the invoice (click or Enter). */
function InvoiceTable({ invoices }: { invoices: Invoice[] }) {
  const router = useRouter();
  return (
    <div className="hidden overflow-hidden rounded-panel border bg-surface md:block">
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead className="pl-4">Número</TableHead>
            <TableHead>Cliente</TableHead>
            <TableHead>Emisión</TableHead>
            <TableHead>Estado</TableHead>
            <TableHead className="pr-4 text-right">Total</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {invoices.map((invoice) => (
            <TableRow
              key={invoice.id}
              className="cursor-pointer"
              onClick={() => router.push(`/invoices/${invoice.id}`)}
            >
              <TableCell className="pl-4 font-medium tabular-nums">
                <Link
                  href={`/invoices/${invoice.id}`}
                  className="rounded-sm focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
                  onClick={(e) => e.stopPropagation()}
                >
                  {invoice.invoice_number || "Sin número"}
                </Link>
                <CreditNoteLine invoice={invoice} />
              </TableCell>
              <TableCell className="max-w-64 truncate">{invoice.client_name || "—"}</TableCell>
              <TableCell className="tabular-nums">{invoice.issue_date ? formatDate(invoice.issue_date) : "—"}</TableCell>
              <TableCell>{invoiceStatus(invoice)}</TableCell>
              <TableCell className="pr-4 text-right">
                <TotalCell invoice={invoice} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

export default function InvoicesPage() {
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [openIssuances, setOpenIssuances] = useState<Issuance[]>([]);

  const applyInvoices = (result: LoadResult<InvoiceListResponse | null>) => {
    setInvoices(result.data?.invoices ?? []);
    setError(result.error);
    setLoading(false);
  };

  // Retry button: reset state, then load
  const fetchInvoices = async () => {
    setLoading(true);
    setError(null);
    applyInvoices(await requestInvoices());
  };

  useEffect(() => {
    // State is applied in the promise callback, not in the effect body
    requestInvoices().then(applyInvoices);
    requestOpenIssuances().then(setOpenIssuances);
  }, []);

  return (
    <Page>
      <PageHeader
        title="Facturas"
        description={
          <>
            <p>Las facturas y notas de crédito que subiste o emitiste. Solo las bloqueadas suman.</p>
            <p className="mt-2 flex flex-wrap gap-x-5 gap-y-1">
              <Link href="/invoices/templates" className={LINK}>
                Plantillas
              </Link>
              <Link href="/invoices/issuances" className={LINK}>
                Emisiones
              </Link>
            </p>
          </>
        }
        actions={
          <>
            {invoices.length > 0 && <UploadInvoiceButton variant="outline" />}
            <Button asChild>
              <Link href="/invoices/issue">
                <Send aria-hidden="true" />
                Emitir factura
              </Link>
            </Button>
          </>
        }
      />
      <OpenIssuancesBanner issuances={openIssuances} />
      {loading ? (
        <div className="space-y-2" aria-busy="true" aria-label="Cargando facturas">
          {Array.from({ length: 5 }, (_, i) => (
            <Skeleton key={i} className="h-14" />
          ))}
        </div>
      ) : error ? (
        <ErrorAlert message={error} onRetry={fetchInvoices} />
      ) : invoices.length === 0 ? (
        <EmptyState />
      ) : (
        <>
          <InvoiceList invoices={invoices} />
          <InvoiceTable invoices={invoices} />
        </>
      )}
    </Page>
  );
}
