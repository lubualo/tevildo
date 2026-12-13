"""
Application settings and configuration.

Loads configuration from environment variables or .env file.
Uses pydantic-settings for type validation and defaults.
"""
from pathlib import Path
from typing import Literal
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # Application paths
    # Note: Default is Docker container path (/app/data)
    # For local development without Docker, override via .env:
    #   TEVILDO_DATA_DIR=/path/to/tevildo/backend/data
    tevildo_data_dir: Path = Path("/app/data")

    # Database configuration (required, env: DATABASE_URL)
    # Postgres via psycopg 3, e.g. postgresql+psycopg://user:pass@host:5432/db
    database_url: str

    # File storage backend for invoice PDFs (env: STORAGE_BACKEND)
    #   local: files under tevildo_data_dir (dev, tests)
    #   blob:  private Vercel Blob store (prod; needs BLOB_READ_WRITE_TOKEN or OIDC)
    storage_backend: Literal["local", "blob"] = "local"

    # Application settings
    app_name: str = "Tevildo"
    debug: bool = False

    # Single-user auth (see app/auth.py). Generate values with:
    #   python -m scripts.hash_password
    tevildo_username: str | None = None
    tevildo_password_hash: SecretStr | None = None  # argon2id PHC string
    session_secret: SecretStr | None = None  # >= 32 random chars
    session_ttl_hours: int = Field(default=12, ge=1, le=24 * 30)
    # Secure cookies work on https and on http://localhost in modern browsers
    cookie_secure: bool = True

    # Model configuration
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",  # Ignore extra env vars
    )


# Single global instance
settings = Settings()
