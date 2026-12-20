"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChevronLeft } from "lucide-react";
import { toast } from "sonner";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorAlert } from "@/components/error-alert";
import { Page, PageHeader } from "@/components/page";
import { TemplateForm, requestTemplateCodes, saveTemplate } from "@/components/template-form";
import { EMPTY_TEMPLATE_FORM, type TemplateCodes, type TemplateFormData } from "@/lib/schemas/templates";

export default function NewTemplatePage() {
  const router = useRouter();
  const [codes, setCodes] = useState<TemplateCodes | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const apply = (result: { codes: TemplateCodes | null; error: string | null }) => {
    setCodes(result.codes);
    setLoadError(result.error);
  };

  useEffect(() => {
    requestTemplateCodes().then(apply);
  }, []);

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
      <PageHeader title="Nueva plantilla" />
      {loadError ? (
        <ErrorAlert message={loadError} onRetry={() => requestTemplateCodes().then(apply)} />
      ) : !codes ? (
        <div className="space-y-4" aria-busy="true" aria-label="Cargando">
          <Skeleton className="h-56" />
          <Skeleton className="h-72" />
        </div>
      ) : (
        <TemplateForm
          initial={EMPTY_TEMPLATE_FORM}
          codes={codes}
          submitLabel="Crear plantilla"
          saving={saving}
          error={error}
          onSubmit={handleSubmit}
        />
      )}
    </Page>
  );
}
