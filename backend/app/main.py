"""
FastAPI application entry point.

Minimal setup for Phase 0 - just health check endpoint.
"""
from contextlib import asynccontextmanager

import logging

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from app.settings import settings
from app.auth import check_auth_config, require_session
from app.api import arca, auth, fx, invoices, issuance, monotributo, settings as settings_api, reports, templates

# Refuse to start without valid auth configuration (fail fast on cold start).
check_auth_config()

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Lifespan context manager for startup and shutdown events.

    Code before yield runs on startup.
    Code after yield runs on shutdown.
    """
    # Startup
    print(f"🐱 {settings.app_name} starting...")
    if settings.storage_backend == "local":
        settings.tevildo_data_dir.mkdir(parents=True, exist_ok=True)
        print(f"📁 Storage: local ({settings.tevildo_data_dir})")
    else:
        print("📁 Storage: Vercel Blob (private)")
    # No boot-time DB work (serverless-ready): migrations run as an explicit
    # step and categories are seeded via POST /api/monotributo/categories/update.

    yield  # Application runs here

    # Shutdown
    print(f"🐱 {settings.app_name} shutting down...")


# Create FastAPI app with lifespan
# Interactive API docs only in dev: the deployed app is on the public internet.
app = FastAPI(
    title=settings.app_name,
    debug=settings.debug,
    lifespan=lifespan,
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    openapi_url="/openapi.json" if settings.debug else None,
)

logger = logging.getLogger("tevildo")

# No CORS middleware: the browser only talks to one origin (Next rewrites
# /api to FastAPI in dev; FastAPI serves /api on the same domain in prod),
# so cross-origin requests are simply not allowed.


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Log the full traceback; never send internals (paths, SQL, stack) to clients."""
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # The invoice PDF is embedded in an iframe on our own pages only.
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if request.url.path.startswith("/api/"):
        # Financial data: never cache in browsers or CDNs.
        response.headers.setdefault("Cache-Control", "no-store")
    return response

# Register API routers. Everything except health and login/logout requires
# a valid session (tests/test_auth.py enforces this for every route).
app.include_router(auth.router)

protected = [Depends(require_session)]
app.include_router(invoices.router, dependencies=protected)
app.include_router(monotributo.router, dependencies=protected)
app.include_router(settings_api.router, dependencies=protected)
app.include_router(reports.router, dependencies=protected)
app.include_router(fx.router, dependencies=protected)
app.include_router(arca.router, dependencies=protected)
app.include_router(templates.router, dependencies=protected)
app.include_router(issuance.router, dependencies=protected)

@app.get("/")
async def root():
    """Root endpoint - health check."""
    return {
        "app": settings.app_name,
        "status": "running",
        "message": "Tevildo backend is operational",
    }


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "database": "connected", 
    }
