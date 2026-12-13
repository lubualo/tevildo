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
