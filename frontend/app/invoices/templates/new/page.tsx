"use client";

import { use, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChevronLeft } from "lucide-react";
import { toast } from "sonner";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorAlert } from "@/components/error-alert";
import { Page, PageHeader } from "@/components/page";
import { TemplateForm, requestTemplateCodes, saveTemplate } from "@/components/template-form";
import { loadJson } from "@/lib/api";
import {
  EMPTY_TEMPLATE_FORM,
  copyToForm,
  templateSchema,
  type TemplateCodes,
  type TemplateFormData,
} from "@/lib/schemas/templates";

const COPY_FAILED = "No se pudo cargar la plantilla a duplicar";

type Loaded = { codes: TemplateCodes | null; initial: TemplateFormData; copyOf: string | null; error: string | null };

/** The codes, and the form to start from: empty, or a copy of `from`. */
async function requestStart(from: string | undefined): Promise<Loaded> {
  if (!from) {
    const result = await requestTemplateCodes();
    return { codes: result.codes, initial: EMPTY_TEMPLATE_FORM, copyOf: null, error: result.error };
  }
  const [templateResult, codesResult] = await Promise.all([
    loadJson<unknown>(`/api/templates/${encodeURIComponent(from)}`, COPY_FAILED),
    requestTemplateCodes(),
  ]);
  const parsed = templateResult.error ? null : templateSchema.safeParse(templateResult.data);
  if (!parsed?.success) {
    return { codes: null, initial: EMPTY_TEMPLATE_FORM, copyOf: null, error: templateResult.error ?? COPY_FAILED };
  }
  return { codes: codesResult.codes, initial: copyToForm(parsed.data), copyOf: parsed.data.name, error: codesResult.error };
}

export default function NewTemplatePage({ searchParams }: { searchParams: Promise<{ from?: string | string[] }> }) {
  const fromParam = use(searchParams).from;
  const from = typeof fromParam === "string" ? fromParam : undefined;
  const router = useRouter();
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    requestStart(from).then(setLoaded);
  }, [from]);

  const retry = async () => {
    setLoaded(null);
    setLoaded(await requestStart(from));
  };

  const handleSubmit = async (data: TemplateFormData) => {
    setSaving(true);
    setError(null);
    const result = await saveTemplate(data);
    setSaving(false);
    if (result.error || !result.template) {
      setError(result.error);
      return;
    }
    toast.success("Plantilla creada");
    router.push("/invoices/templates");
  };

  return (
    <Page className="max-w-2xl">
      <Link
        href="/invoices/templates"
        className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="size-4" aria-hidden="true" />
        Plantillas
      </Link>
      <PageHeader
        title="Nueva plantilla"
        description={loaded?.copyOf ? `Copia de «${loaded.copyOf}». Completá los datos del cliente nuevo.` : undefined}
      />
      {!loaded ? (
        <div className="space-y-4" aria-busy="true" aria-label="Cargando">
          <Skeleton className="h-56" />
          <Skeleton className="h-72" />
        </div>
      ) : !loaded.codes ? (
        <ErrorAlert message={loaded.error} onRetry={retry} />
      ) : (
        <TemplateForm
          initial={loaded.initial}
          codes={loaded.codes}
          submitLabel="Crear plantilla"
          saving={saving}
          error={error}
          onSubmit={handleSubmit}
        />
      )}
    </Page>
  );
}
