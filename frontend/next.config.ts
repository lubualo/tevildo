import type { NextConfig } from "next";

// In dev, /api/* is proxied to the FastAPI backend so the browser only ever
// talks to one origin (session cookie is same-origin, no CORS).
// On Vercel, FastAPI serves /api on the same domain and BACKEND_URL is unset.
const backendUrl =
  process.env.BACKEND_URL ?? (process.env.NODE_ENV === "development" ? "http://localhost:8000" : undefined);

// Reading the last numbers from ARCA can take two logins (50 s each) and two
// queries (20 s each); the proxy would give up after 30 s.
const PROXY_TIMEOUT_MS = 150_000;

const nextConfig: NextConfig = {
  experimental: { proxyTimeout: PROXY_TIMEOUT_MS },
  // The e2e stack's browser reaches the dev server by its compose hostname.
  allowedDevOrigins: ["frontend-e2e"],
  async redirects() {
    // Upload moved into a dialog on the invoices page; old bookmarks land there
    return [{ source: "/upload", destination: "/invoices", permanent: false }];
  },
  async rewrites() {
    if (!backendUrl) return [];
    return [{ source: "/api/:path*", destination: `${backendUrl}/api/:path*` }];
  },
};

export default nextConfig;
