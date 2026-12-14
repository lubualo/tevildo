import { AlertCircle } from "lucide-react";

interface ErrorAlertProps {
  message: string | null | undefined;
  onRetry?: () => void;
}

/** Consistent inline error banner for failed API requests. */
export function ErrorAlert({ message, onRetry }: ErrorAlertProps) {
  if (!message) return null;
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-md border border-destructive/30 bg-status-danger-tint px-4 py-3 text-sm text-destructive"
    >
      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
      <p className="flex-1">{message}</p>
      {onRetry && (
        <button type="button" onClick={onRetry} className="font-medium underline underline-offset-4">
          Reintentar
        </button>
      )}
    </div>
  );
}
