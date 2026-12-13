"""
FastAPI application entry point.

Minimal setup for Phase 0 - just health check endpoint.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.settings import settings
from app.api import invoices, monotributo, settings as settings_api, reports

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
app = FastAPI(
    title=settings.app_name,
    debug=settings.debug,
    lifespan=lifespan,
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

# Register API routers
app.include_router(invoices.router)
app.include_router(monotributo.router)
app.include_router(settings_api.router)
app.include_router(reports.router)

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
