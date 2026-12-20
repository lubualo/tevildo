"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ChevronLeft, Copy, FileStack, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorAlert } from "@/components/error-alert";
import { Page, PageHeader } from "@/components/page";
import { loadJson } from "@/lib/api";
import { formatInCurrency } from "@/lib/format";
import { templateListSchema, type InvoiceTemplate } from "@/lib/schemas/templates";

const LOAD_FAILED = "No se pudieron cargar las plantillas";

async function requestTemplates(): Promise<{ templates: InvoiceTemplate[]; error: string | null }> {
  const result = await loadJson<unknown>("/api/templates", LOAD_FAILED);
  if (result.error) return { templates: [], error: result.error };
  const parsed = templateListSchema.safeParse(result.data);
  return parsed.success ? { templates: parsed.data, error: null } : { templates: [], error: LOAD_FAILED };
}

function NewTemplateButton() {
  return (
    <Button asChild>
      <Link href="/invoices/templates/new">
        <Plus aria-hidden="true" />
        Nueva plantilla
      </Link>
    </Button>
  );
}

function EmptyState() {
  return (
    <div className="flex flex-col items-start gap-4 rounded-panel border border-dashed bg-surface p-8 sm:items-center sm:text-center">
      <FileStack className="size-6 text-muted-foreground" aria-hidden="true" />
      <div>
        <p className="font-medium">Todavía no hay plantillas</p>
        <p className="text-sm text-muted-foreground">
          Guardá una por cada factura que hacés seguido: el cliente, lo que facturás y el monto habitual.
        </p>
      </div>
      <NewTemplateButton />
    </div>
  );
}

function TemplateRow({ template }: { template: InvoiceTemplate }) {
  return (
    // The row opens the template; Duplicar is its own link beside it (links can't nest)
    <li className="flex items-center gap-2 pr-3 hover:bg-wash sm:pr-4">
      <Link
        href={`/invoices/templates/${template.id}`}
        className="flex min-w-0 flex-1 flex-col gap-1 py-3 pl-4 focus-visible:bg-wash focus-visible:outline-none sm:flex-row sm:items-start sm:justify-between sm:gap-4 sm:pl-5"
      >
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">{template.name}</p>
          <p className="truncate text-sm text-muted-foreground">{template.client_name}</p>
        </div>
        {/* Phones: under the name; from sm up: on the right */}
        <div className="text-sm sm:shrink-0 sm:text-right">
          <p className="tabular-nums">
            {template.amount !== null ? formatInCurrency(template.amount, template.currency) : "Monto a definir"}
          </p>
          <p className="text-muted-foreground tabular-nums">
            Factura {template.invoice_type}, punto de venta {template.point_of_sale}
          </p>
        </div>
      </Link>
      <Button variant="ghost" size="sm" asChild className="shrink-0">
        <Link href={`/invoices/templates/new?from=${template.id}`} aria-label={`Duplicar ${template.name}`}>
          <Copy aria-hidden="true" />
          <span className="hidden sm:inline">Duplicar</span>
        </Link>
      </Button>
    </li>
  );
}

export default function TemplatesPage() {
  const [templates, setTemplates] = useState<InvoiceTemplate[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const apply = (result: { templates: InvoiceTemplate[]; error: string | null }) => {
    setTemplates(result.templates);
    setError(result.error);
    setLoading(false);
  };

  const retry = async () => {
    setLoading(true);
    setError(null);
    apply(await requestTemplates());
  };

  useEffect(() => {
    requestTemplates().then(apply);
  }, []);

  return (
    <Page className="max-w-3xl">
      <Link
        href="/invoices"
        className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="size-4" aria-hidden="true" />
        Facturas
      </Link>
      <PageHeader
        title="Plantillas"
        description="Las facturas que emitís seguido. Al emitir, elegís una y se completan sus datos."
        actions={templates.length > 0 && <NewTemplateButton />}
      />
      {loading ? (
        <div className="space-y-2" aria-busy="true" aria-label="Cargando plantillas">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-16" />
          ))}
        </div>
      ) : error ? (
        <ErrorAlert message={error} onRetry={retry} />
      ) : templates.length === 0 ? (
        <EmptyState />
      ) : (
        <ul className="divide-y rounded-panel border bg-surface">
          {templates.map((template) => (
            <TemplateRow key={template.id} template={template} />
          ))}
        </ul>
      )}
    </Page>
  );
}
