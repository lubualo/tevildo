/**
 * Fetch wrapper for the Tevildo API.
 *
 * All API calls use relative `/api/...` paths: same origin as the frontend
 * (Next rewrites proxy them to FastAPI in dev; on Vercel FastAPI serves /api
 * on the same domain), so the httpOnly session cookie is sent automatically.
 *
 * A 401 means the session is missing or expired: redirect to /login and come
 * back to the current page afterwards.
 */
export async function apiFetch(input: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(input, { credentials: "same-origin", ...init });

  if (response.status === 401 && typeof window !== "undefined" && window.location.pathname !== "/login") {
    const next = window.location.pathname + window.location.search;
    window.location.assign(`/login?next=${encodeURIComponent(next)}`);
  }

  return response;
}

/** Only allow same-site relative redirect targets (blocks //evil.com and URLs). */
export function safeNextPath(next: string | null | undefined): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) {
    return "/";
  }
  return next;
}

/** Upload limit enforced by the backend (Vercel Functions cap bodies at 4.5 MB). */
export const MAX_UPLOAD_BYTES = 4 * 1024 * 1024;

type ValidationIssue = { loc?: (string | number)[]; msg?: string };

/**
 * Human-readable message for a failed API response.
 * Handles FastAPI's `{"detail": "..."}` and 422 `{"detail": [{loc, msg}, ...]}`.
 */
export async function apiErrorMessage(response: Response, fallback: string): Promise<string> {
  try {
    const body = await response.json();
    const detail = body?.detail;
    if (typeof detail === "string" && detail) {
      return detail;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      return (detail as ValidationIssue[])
        .map((issue) => {
          const field = issue.loc?.filter((part) => part !== "body").join(".");
          return field ? `${field}: ${issue.msg}` : issue.msg;
        })
        .filter(Boolean)
        .join("; ");
    }
  } catch {
    // Not JSON (e.g. proxy error page): use the fallback
  }
  if (response.status >= 500) {
    return `${fallback} (server error, please try again)`;
  }
  return fallback;
}

/**
 * Download an API file response (Excel/ZIP exports) via fetch, so failures
 * show up as inline errors instead of a new tab with raw JSON.
 * Returns an error message, or null on success.
 */
export async function downloadFile(path: string, fallbackName: string): Promise<string | null> {
  let response: Response;
  try {
    response = await apiFetch(path);
  } catch {
    return "Could not reach the server. Please try again.";
  }
  if (!response.ok) {
    return apiErrorMessage(response, "Export failed");
  }

  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="?([^";]+)"?/i.exec(disposition);
  const filename = match?.[1] ?? fallbackName;

  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
  return null;
}
