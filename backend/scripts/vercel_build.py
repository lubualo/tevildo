"""
Vercel build step for the backend service: apply pending migrations.

Runs as the FastAPI build command ([tool.vercel.scripts] in pyproject.toml),
after dependencies are installed and before the deployment goes live:

    python -m scripts.vercel_build

- Migrates the database of the environment being built (production or
  preview) through its direct connection (DATABASE_URL_UNPOOLED).
- Never runs at function startup: a cold start does no database work.
- A Postgres advisory lock serializes concurrent builds of the same
  environment.
- Any failure exits non-zero, which fails the build: nothing is deployed.
  Postgres DDL is transactional, so a failed migration leaves no partial
  schema behind.

Locally, migrations run with `make migrate` instead.
"""
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.database import make_engine
from app.settings import settings

ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"
DEPLOY_ENVIRONMENTS = ("production", "preview")

# Arbitrary, fixed key for pg_advisory_lock ("tevildo" in ASCII, fits a bigint).
MIGRATION_LOCK_KEY = 0x74_65_76_69_6C_64_6F


class BuildError(Exception):
    """The build must not continue."""


def deploy_environment(env: Mapping[str, str]) -> str:
    """The Vercel environment being built; refuses anything else."""
    if env.get("VERCEL") != "1":
        raise BuildError("Not a Vercel build (VERCEL != 1). Locally, run `make migrate`.")
    vercel_env = env.get("VERCEL_ENV", "")
    if vercel_env not in DEPLOY_ENVIRONMENTS:
        raise BuildError(
            f"Unsupported VERCEL_ENV {vercel_env!r}; expected one of {', '.join(DEPLOY_ENVIRONMENTS)}."
        )
    return vercel_env


def _current_revision(conn: Connection) -> str | None:
    return MigrationContext.configure(conn).get_current_revision()


def migrate(engine: Engine) -> tuple[str | None, str | None]:
    """Upgrade to head while holding the migration lock; returns (before, after)."""
    with engine.connect() as conn:
        # Session-level lock: survives the commits below, released in finally.
        conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY})
        conn.commit()
        try:
            before = _current_revision(conn)
            cfg = Config(str(ALEMBIC_INI))
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
            conn.commit()
            after = _current_revision(conn)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY})
            conn.commit()
    return before, after


def main() -> int:
    try:
        vercel_env = deploy_environment(os.environ)
    except BuildError as exc:
        print(f"Migration step refused: {exc}", file=sys.stderr)
        return 1

    if settings.database_url_unpooled is None:
        # Through the pooler (PgBouncer, transaction mode) the session-level
        # migration lock would not hold, and DDL should not go through it.
        print("Migration step refused: DATABASE_URL_UNPOOLED is not set.", file=sys.stderr)
        return 1

    engine = make_engine(settings.admin_database_url)
    url = engine.url
    print(f"Migrating {vercel_env} database {url.host}/{url.database}")
    try:
        before, after = migrate(engine)
    except Exception as exc:
        # libpq/Alembic messages name hosts and SQL, never the password.
        print(f"Migration FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        print("Build aborted: nothing was deployed.", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    print(f"Schema revision: {before} -> {after}" if before != after else f"Schema up to date at {after}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
