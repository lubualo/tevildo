"use client";

/**
 * "Subir factura": a dialog from `md` up, a bottom drawer on phones. After
 * the upload, the invoice opens so its parsed data can be reviewed.
 */
import { useId, useState } from "react";
import { useRouter } from "next/navigation";
import { FileUp, LoaderCircle, Upload } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  Drawer,
  DrawerContent,
  DrawerDescription,
  DrawerHeader,
  DrawerTitle,
  DrawerTrigger,
} from "@/components/ui/drawer";
import { ErrorAlert } from "@/components/error-alert";
import { DESKTOP_QUERY, useMediaQuery } from "@/hooks/use-media-query";
import { MAX_UPLOAD_BYTES, NETWORK_ERROR, apiErrorMessage, apiFetch } from "@/lib/api";
import { cn } from "@/lib/utils";

const BYTES_PER_MB = 1024 * 1024;
const TITLE = "Subir factura";
const DESCRIPTION =
  "El PDF de la factura o de la nota de crédito, tal como lo emitió ARCA. Después revisás los datos leídos y la bloqueás.";

type UploadResult = { ok: true; id: string } | { ok: false; error: string };

function checkFile(file: File): string | null {
  if (file.type !== "application/pdf") {
    return "Solo se aceptan archivos PDF.";
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    return `El archivo pesa más de ${MAX_UPLOAD_BYTES / BYTES_PER_MB} MB.`;
  }
  return null;
}

async function uploadFile(file: File): Promise<UploadResult> {
  const formData = new FormData();
  formData.append("file", file);
  try {
    const response = await apiFetch("/api/invoices/upload", { method: "POST", body: formData });
    if (!response.ok) {
      return { ok: false, error: await apiErrorMessage(response, "No se pudo subir la factura") };
    }
    const body: { id: string } = await response.json();
    return { ok: true, id: body.id };
  } catch {
    return { ok: false, error: NETWORK_ERROR };
  }
}

function UploadForm({ onUploaded }: { onUploaded: (id: string) => void }) {
  const inputId = useId();
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleFile = async (file: File | undefined) => {
    if (!file || uploading) return;
    const problem = checkFile(file);
    if (problem) {
      setError(problem);
      return;
    }
    setError(null);
    setUploading(true);
    const result = await uploadFile(file);
    setUploading(false);
    if (result.ok) {
      onUploaded(result.id);
    } else {
      setError(result.error);
    }
  };

  return (
    <div className="space-y-3">
      <label
        htmlFor={inputId}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          handleFile(e.dataTransfer.files[0]);
        }}
        className={cn(
          "flex min-h-44 cursor-pointer flex-col items-center justify-center gap-2 rounded-panel border border-dashed px-4 py-8 text-center transition-colors",
          "has-[input:focus-visible]:ring-[3px] has-[input:focus-visible]:ring-ring/50",
          dragging ? "border-celeste bg-celeste-tint" : "border-ink/25 bg-paper hover:border-ink/40",
          uploading && "pointer-events-none opacity-70",
        )}
      >
        {uploading ? (
          <LoaderCircle className="size-6 animate-spin text-muted-foreground" aria-hidden="true" />
        ) : (
          <FileUp className="size-6 text-muted-foreground" aria-hidden="true" />
        )}
        <span className="text-sm font-medium">
          {uploading ? "Subiendo y leyendo la factura…" : "Elegí el PDF o arrastralo acá"}
        </span>
        <span className="text-xs text-muted-foreground">PDF de hasta {MAX_UPLOAD_BYTES / BYTES_PER_MB} MB</span>
        <input
          id={inputId}
          type="file"
          accept=".pdf,application/pdf"
          className="sr-only"
          disabled={uploading}
          onChange={(e) => {
            handleFile(e.target.files?.[0]);
            e.target.value = ""; // the same file can be picked again after an error
          }}
        />
      </label>
      <ErrorAlert message={error} />
    </div>
  );
}

export function UploadInvoiceButton({ variant = "default" }: { variant?: "default" | "outline" }) {
  const router = useRouter();
  const isDesktop = useMediaQuery(DESKTOP_QUERY);
  const [open, setOpen] = useState(false);

  const handleUploaded = (id: string) => {
    setOpen(false);
    toast.success("Factura subida", { description: "Revisá los datos leídos y guardalos." });
    router.push(`/invoices/${id}`);
  };

  const trigger = (
    <Button variant={variant}>
      <Upload aria-hidden="true" />
      {TITLE}
    </Button>
  );

  if (isDesktop) {
    return (
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogTrigger asChild>{trigger}</DialogTrigger>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{TITLE}</DialogTitle>
            <DialogDescription>{DESCRIPTION}</DialogDescription>
          </DialogHeader>
          <UploadForm onUploaded={handleUploaded} />
        </DialogContent>
      </Dialog>
    );
  }

  return (
    <Drawer open={open} onOpenChange={setOpen}>
      <DrawerTrigger asChild>{trigger}</DrawerTrigger>
      <DrawerContent>
        <DrawerHeader>
          <DrawerTitle>{TITLE}</DrawerTitle>
          <DrawerDescription>{DESCRIPTION}</DrawerDescription>
        </DrawerHeader>
        <div className="p-4 pb-6">
          <UploadForm onUploaded={handleUploaded} />
        </div>
      </DrawerContent>
    </Drawer>
  );
}
