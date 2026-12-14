"""
Prepare a clean database for the Playwright end-to-end run.

Usage (inside the e2e backend container, before the server starts):
    python -m scripts.e2e_prepare

Steps: create the database if missing, drop and recreate its schema, run the
Alembic chain, and seed one category version from the saved ARCA page
(tests/fixtures/arca_categorias.html) plus one dólar MEP quote
(E2E_MEP_RATE, fetched now), so no test depends on the network.

Safety: refuses to run unless the target database name ends with "_e2e".
It must never touch the dev or production database.
"""
import sys
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
from bs4 import BeautifulSoup
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

BACKEND_DIR = Path(__file__).resolve().parent.parent
ARCA_FIXTURE = BACKEND_DIR / "tests" / "fixtures" / "arca_categorias.html"
E2E_SUFFIX = "_e2e"
# Seeded MEP quote (ARS per USD); the e2e specs compute US$ figures with it
E2E_MEP_RATE = Decimal("1500.0000")


def main() -> int:
    from app.settings import settings

    url = make_url(settings.database_url)
    if not (url.database or "").endswith(E2E_SUFFIX):
        print(f"Refusing to run: database {url.database!r} does not end with {E2E_SUFFIX!r}", file=sys.stderr)
        return 1

    # Create the database if needed (connect to the server's default DB).
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database}).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()

    from app.database import engine
    from app.models import FxReferenceRate, MonotributoCategoryLimit, MonotributoCategoryVersion
    from app.services.arca_scraper import ARCAScraper

    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(Config(str(BACKEND_DIR / "alembic.ini")), "head")

    scraper = ARCAScraper()
    scraper.html_content = ARCA_FIXTURE.read_bytes()
    scraper.soup = BeautifulSoup(scraper.html_content, "html.parser")
    now = datetime.now(timezone.utc)
    with Session(engine) as session:
        version = MonotributoCategoryVersion(
            id=str(uuid.uuid4()),
            name="e2e-fixture",
            valid_from="2025-01-01",
            valid_to=None,
            notes="Seeded from tests/fixtures/arca_categorias.html",
            created_at=now,
        )
        session.add(version)
        for category in scraper.parse_categories():
            session.add(MonotributoCategoryLimit(id=str(uuid.uuid4()), version_id=version.id, created_at=now, **category))
        # Fetched "now", so the API serves it as fresh (not stale)
        naive_now = now.replace(tzinfo=None)
        session.add(FxReferenceRate(
            id=str(uuid.uuid4()), kind="MEP", source="e2e-fixture", quoted_at=naive_now,
            buy=E2E_MEP_RATE, sell=E2E_MEP_RATE, fetched_at=naive_now,
        ))
        session.commit()

    print(f"e2e database {url.database!r} ready")
    return 0


if __name__ == "__main__":
    sys.exit(main())
