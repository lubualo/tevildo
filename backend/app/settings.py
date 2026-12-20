"""
Application settings and configuration.

Loads configuration from environment variables or .env file.
Uses pydantic-settings for type validation and defaults.
"""
from pathlib import Path
from typing import Literal
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Neon (and most hosts) hand out libpq-style URLs; SQLAlchemy needs the
# driver in the scheme, and plain "postgresql://" would select psycopg2.
_LIBPQ_SCHEMES = ("postgres://", "postgresql://")
PSYCOPG_SCHEME = "postgresql+psycopg://"


def normalize_postgres_url(url: str) -> str:
    """Point libpq-style Postgres URLs at psycopg 3; leave anything else as is."""
    for scheme in _LIBPQ_SCHEMES:
        if url.startswith(scheme):
            return PSYCOPG_SCHEME + url[len(scheme):]
    return url


def strip_pasted(value: str) -> str:
    """
    Drop surrounding whitespace and one pair of matching quotes.

    `scripts.hash_password` prints values quoted for .env files (where the
    quotes keep `$` literal); pasted with the quotes into a hosting dashboard,
    the quotes would become part of the value.
    """
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1].strip()
    return value


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # Application paths
    # Note: Default is Docker container path (/app/data)
    # For local development without Docker, override via .env:
    #   TEVILDO_DATA_DIR=/path/to/tevildo/backend/data
    tevildo_data_dir: Path = Path("/app/data")

    # Database configuration (required, env: DATABASE_URL)
    # Postgres via psycopg 3, e.g. postgresql+psycopg://user:pass@host:5432/db
    # On Vercel this is Neon's pooled URL (PgBouncer, transaction mode).
    database_url: str

    # Direct (unpooled) connection for migrations and the data copy
    # (env: DATABASE_URL_UNPOOLED, set by the Neon integration). Session-level
    # features such as advisory locks need it. Unset locally.
    database_url_unpooled: str | None = None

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

    # Ask dolarapi.com / ArgentinaDatos for the dólar MEP shown next to ARS
    # (services/fx_reference.py). Tests and the e2e stack turn it off so they
    # never reach the internet; the last stored quote is used instead.
    fx_fetch_enabled: bool = True

    # Allow calls to ARCA's web services (services/arca). Tests and the e2e
    # stack turn it off so they never reach ARCA.
    arca_enabled: bool = True

    # The certificate Tevildo logs in to ARCA with (services/arca/credentials.py).
    # Base64 of the PEM files, so they fit in one line; `make arca-cert` and
    # `make arca-cert-finish` produce them. Optional: without them the app works
    # and Ajustes says "Sin configurar". Test environment (homologación) only.
    arca_cuit: str | None = None
    arca_cert_b64: SecretStr | None = None
    arca_key_b64: SecretStr | None = None

    # Model configuration
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",  # Ignore extra env vars
    )

    @field_validator("database_url", "database_url_unpooled", mode="before")
    @classmethod
    def _use_psycopg(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return normalize_postgres_url(value) if value else None
        return value

    @field_validator(
        "tevildo_username", "tevildo_password_hash", "session_secret",
        "arca_cuit", "arca_cert_b64", "arca_key_b64",
        mode="before",
    )
    @classmethod
    def _strip_pasted(cls, value: object) -> object:
        if isinstance(value, str):
            return strip_pasted(value) or None
        return value

    @property
    def admin_database_url(self) -> str:
        """URL for schema migrations and bulk copies: direct when available."""
        return self.database_url_unpooled or self.database_url


# Single global instance
settings = Settings()
