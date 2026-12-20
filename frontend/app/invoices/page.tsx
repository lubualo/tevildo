"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { FileStack, FileText } from "lucide-react";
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
import { type Invoice } from "@/lib/schemas/invoice";
import { type LoadResult, loadJson } from "@/lib/api";
import { formatArs, formatDate, formatInCurrency } from "@/lib/format";
import { ErrorAlert } from "@/components/error-alert";
import { InvoiceStatus } from "@/components/invoice-status";
import { Page, PageHeader } from "@/components/page";
import { UploadInvoiceButton } from "@/components/upload-invoice";

interface InvoiceListResponse {
  invoices: Invoice[];
  total: number;
  skip: number;
  limit: number;
}

const requestInvoices = () => loadJson<InvoiceListResponse>("/api/invoices", "No se pudieron cargar las facturas");

function TotalCell({ invoice }: { invoice: Invoice }) {
  const foreign = invoice.currency && invoice.currency !== "ARS" && invoice.total_original !== null;
  return (
    <>
      <span className="tabular-nums">{invoice.total_ars !== null ? formatArs(invoice.total_ars) : "—"}</span>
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
        <p className="text-sm text-muted-foreground">Subí el PDF de tu primera factura para empezar.</p>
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
              <p className="truncate text-sm text-muted-foreground">{invoice.client_name || "Sin cliente"}</p>
              <p className="mt-1 text-xs text-muted-foreground tabular-nums">
                {invoice.issue_date ? formatDate(invoice.issue_date) : "Sin fecha"}
              </p>
            </div>
            <div className="flex shrink-0 flex-col items-end gap-1.5 text-right text-sm">
              <div>
                <TotalCell invoice={invoice} />
              </div>
              <InvoiceStatus status={invoice.status} locked={invoice.locked_at !== null} />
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
              </TableCell>
              <TableCell className="max-w-64 truncate">{invoice.client_name || "—"}</TableCell>
              <TableCell className="tabular-nums">{invoice.issue_date ? formatDate(invoice.issue_date) : "—"}</TableCell>
              <TableCell>
                <InvoiceStatus status={invoice.status} locked={invoice.locked_at !== null} />
              </TableCell>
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
  }, []);

  return (
    <Page>
      <PageHeader
        title="Facturas"
        description="Las facturas que subiste. Bloqueá cada una cuando sus datos estén completos: solo las bloqueadas suman."
        actions={
          <>
            <Button variant="outline" asChild>
              <Link href="/invoices/templates">
                <FileStack aria-hidden="true" />
                Plantillas
              </Link>
            </Button>
            {invoices.length > 0 && <UploadInvoiceButton />}
          </>
        }
      />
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
