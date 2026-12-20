"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Archive, ChevronLeft, Copy } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { ErrorAlert } from "@/components/error-alert";
import { Page, PageHeader, Panel } from "@/components/page";
import { TemplateForm, requestTemplateCodes, saveTemplate } from "@/components/template-form";
import { NETWORK_ERROR, apiErrorMessage, apiFetch, loadJson } from "@/lib/api";
import { formatTimestampDate } from "@/lib/format";
import {
  templateSchema,
  templateToForm,
  type InvoiceTemplate,
  type TemplateCodes,
  type TemplateFormData,
} from "@/lib/schemas/templates";

const LOAD_FAILED = "No se pudo cargar la plantilla";

type Loaded = { template: InvoiceTemplate | null; codes: TemplateCodes | null; error: string | null };

async function requestAll(id: string): Promise<Loaded> {
  const [templateResult, codesResult] = await Promise.all([
    loadJson<unknown>(`/api/templates/${id}`, LOAD_FAILED),
    requestTemplateCodes(),
  ]);
  if (templateResult.error) return { template: null, codes: null, error: templateResult.error };
  const parsed = templateSchema.safeParse(templateResult.data);
  if (!parsed.success) return { template: null, codes: null, error: LOAD_FAILED };
  return { template: parsed.data, codes: codesResult.codes, error: codesResult.error };
}

function ArchiveButton({ template, onArchived }: { template: InvoiceTemplate; onArchived: () => void }) {
  const [error, setError] = useState<string | null>(null);

  const handleArchive = async () => {
    setError(null);
    try {
      const response = await apiFetch(`/api/templates/${template.id}/archive`, { method: "POST" });
      if (!response.ok) {
        setError(await apiErrorMessage(response, "No se pudo archivar la plantilla"));
        return;
      }
      onArchived();
    } catch {
      setError(NETWORK_ERROR);
    }
  };

  return (
    <div className="flex flex-col items-end gap-2">
      <AlertDialog>
        <AlertDialogTrigger asChild>
          <Button variant="outline" size="sm">
            <Archive aria-hidden="true" />
            Archivar
          </Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>¿Archivar «{template.name}»?</AlertDialogTitle>
            <AlertDialogDescription>
              Deja de aparecer al emitir y ya no se puede editar. Las facturas emitidas con ella no cambian.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction onClick={handleArchive}>Archivar</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <ErrorAlert message={error} />
    </div>
  );
}

export default function EditTemplatePage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    requestAll(id).then(setLoaded);
  }, [id]);

  const retry = async () => {
    setLoaded(null);
    setLoaded(await requestAll(id));
  };

  const handleSubmit = async (data: TemplateFormData) => {
    setSaving(true);
    setError(null);
    const result = await saveTemplate(data, id);
    setSaving(false);
    if (result.error || !result.template) {
      setError(result.error);
      return;
    }
    toast.success("Plantilla guardada");
    router.push("/invoices/templates");
  };

  const handleArchived = () => {
    toast.success("Plantilla archivada");
    router.push("/invoices/templates");
  };

  const template = loaded?.template;

  return (
    <Page className="max-w-2xl">
      <Link
        href="/invoices/templates"
        className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ChevronLeft className="size-4" aria-hidden="true" />
        Plantillas
      </Link>
      {!loaded ? (
        <div className="space-y-4" aria-busy="true" aria-label="Cargando plantilla">
          <Skeleton className="h-12 w-64" />
          <Skeleton className="h-56" />
          <Skeleton className="h-72" />
        </div>
      ) : !template ? (
        <ErrorAlert message={loaded.error} onRetry={retry} />
      ) : template.archived_at ? (
        <>
          <PageHeader title={template.name} />
          <Panel>
            <p className="text-sm">
              Esta plantilla se archivó el {formatTimestampDate(template.archived_at)}: ya no aparece al emitir y no se
              puede editar.
            </p>
          </Panel>
        </>
      ) : (
        <>
          <PageHeader
            title={template.name}
            description="Los cambios valen para las próximas facturas. Las ya emitidas no cambian."
            actions={
              <>
                <Button variant="outline" size="sm" asChild>
                  <Link href={`/invoices/templates/new?from=${template.id}`}>
                    <Copy aria-hidden="true" />
                    Duplicar
                  </Link>
                </Button>
                <ArchiveButton template={template} onArchived={handleArchived} />
              </>
            }
          />
          {loaded.codes ? (
            <TemplateForm
              initial={templateToForm(template)}
              codes={loaded.codes}
              submitLabel="Guardar cambios"
              saving={saving}
              error={error}
              onSubmit={handleSubmit}
            />
          ) : (
            <ErrorAlert message={loaded.error} onRetry={retry} />
          )}
        </>
      )}
    </Page>
  );
}
