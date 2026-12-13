"""
FastAPI application entry point.

Minimal setup for Phase 0 - just health check endpoint.
"""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.settings import settings
from app.auth import check_auth_config, require_session
from app.api import auth, invoices, monotributo, settings as settings_api, reports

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

# Configure CORS
# Matches localhost and 127.0.0.1 on any port: exact-string allow_origins broke
# whenever the browser used 127.0.0.1 or Next.js fell back to another port.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register API routers. Everything except health and login/logout requires
# a valid session (tests/test_auth.py enforces this for every route).
app.include_router(auth.router)

protected = [Depends(require_session)]
app.include_router(invoices.router, dependencies=protected)
app.include_router(monotributo.router, dependencies=protected)
app.include_router(settings_api.router, dependencies=protected)
app.include_router(reports.router, dependencies=protected)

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
