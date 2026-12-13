import { NextResponse, type NextRequest } from "next/server";

// Next 16 "proxy" (formerly middleware): send visitors without a session
// cookie to /login. This only checks that the cookie exists; the backend
// verifies its signature on every API call (and apiFetch handles 401s).
const SESSION_COOKIE = "tevildo_session";

export function proxy(request: NextRequest) {
  if (request.cookies.has(SESSION_COOKIE)) {
    return NextResponse.next();
  }
  const loginUrl = new URL("/login", request.url);
  const next = request.nextUrl.pathname + request.nextUrl.search;
  if (next !== "/") {
    loginUrl.searchParams.set("next", next);
  }
  return NextResponse.redirect(loginUrl);
}

export const config = {
  // Everything except the login page, the API, Next internals and static files.
  matcher: ["/((?!login|api|_next/static|_next/image|favicon\\.ico|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico)$).*)"],
};
