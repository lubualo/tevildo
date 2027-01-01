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
    // Full navigation on purpose: drop all client state of the expired session.
    // (Not a component, so the Next router isn't available here.)
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign(`/login?next=${encodeURIComponent(next)}`);
  }

  return response;
}

/** End the session and go to the login page. */
export async function logout(): Promise<void> {
  try {
    await apiFetch("/api/auth/logout", { method: "POST" });
  } finally {
    // Full navigation on purpose: logout must drop all client-side state.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/login");
  }
}

/** Only allow same-site relative redirect targets (blocks //evil.com and URLs). */
export function safeNextPath(next: string | null | undefined): string {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) {
    return "/";
  }
  return next;
}

/** Shown when the request never got an answer (offline, server down). */
export const NETWORK_ERROR = "No se pudo conectar con el servidor. Probá de nuevo.";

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
    return `${fallback} (error del servidor, probá de nuevo)`;
  }
  return fallback;
}

const SERVER_ERROR = 500;
/** What our API answers when it refuses before doing anything: ARCA failed earlier, or isn't set up. */
const REFUSED_BEFOREHAND = [502, 503];

/**
 * True when a failed answer doesn't say whether the request was carried out:
 * the server broke or timed out somewhere along the way. Our API's own 502 and
 * 503 carry a `detail` and come before anything is sent; the same codes
 * without one come from the hosting.
 */
export async function outcomeUnknown(response: Response): Promise<boolean> {
  if (response.status < SERVER_ERROR) return false;
  if (!REFUSED_BEFOREHAND.includes(response.status)) return true;
  const body = await response.clone().json().catch(() => null);
  return typeof body?.detail !== "string";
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
    return NETWORK_ERROR;
  }
  if (!response.ok) {
    return apiErrorMessage(response, "No se pudo exportar");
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

export type LoadResult<T> = { data: T; error: null } | { data: null; error: string };

/**
 * GET a JSON resource without touching component state, so pages can apply
 * the result from a promise callback (keeps setState out of effect bodies).
 * With `notFoundAsNull`, a 404 is a normal "no data yet" result.
 */
export async function loadJson<T>(
  path: string,
  fallback: string,
  options: { notFoundAsNull?: boolean } = {},
): Promise<LoadResult<T | null>> {
  try {
    const response = await apiFetch(path);
    if (options.notFoundAsNull && response.status === 404) {
      return { data: null, error: null };
    }
    if (!response.ok) {
      return { data: null, error: await apiErrorMessage(response, fallback) };
    }
    return { data: (await response.json()) as T, error: null };
  } catch {
    return { data: null, error: NETWORK_ERROR };
  }
}
