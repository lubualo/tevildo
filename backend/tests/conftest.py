"""
Shared pytest fixtures.

Tests run against a real Postgres database (TEST_DATABASE_URL, the
`tevildo_test` database in docker-compose), never the dev database.
The schema is rebuilt from the Alembic chain once per session; every test
runs inside a transaction that is rolled back afterwards.
"""
import os
import tempfile
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
if not TEST_DATABASE_URL:
    pytest.exit("TEST_DATABASE_URL is not set (run tests via `make test`).", returncode=2)

# Must happen before any `app` import: settings and engine are module-level.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["TEVILDO_DATA_DIR"] = tempfile.mkdtemp(prefix="tevildo-test-data-")
os.environ["DEBUG"] = "False"

# Test credentials (never used outside tests)
TEST_USERNAME = "tester"
TEST_PASSWORD = "correct horse battery staple"
from argon2 import PasswordHasher  # noqa: E402

os.environ["TEVILDO_USERNAME"] = TEST_USERNAME
os.environ["TEVILDO_PASSWORD_HASH"] = PasswordHasher().hash(TEST_PASSWORD)
os.environ["SESSION_SECRET"] = "test-secret-" + "x" * 40
os.environ["COOKIE_SECURE"] = "True"
# Never reach the dollar-rate providers from tests (they are stubbed)
os.environ["FX_FETCH_ENABLED"] = "False"
# Never reach ARCA from tests (its transport is stubbed)
os.environ["ARCA_ENABLED"] = "False"
# Never use the real certificate of backend/.env; tests make their own
for name in ("ARCA_CUIT", "ARCA_CERT_B64", "ARCA_KEY_B64"):
    os.environ[name] = ""

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.database import engine, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MonotributoCategoryLimit, MonotributoCategoryVersion  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parent.parent
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
SAMPLE_DIR = BACKEND_DIR / "data" / "sample"


def alembic_config() -> Config:
    return Config(str(BACKEND_DIR / "alembic.ini"))


@pytest.fixture(scope="session")
def migrated_engine():
    """Fresh schema built by running the committed migration chain."""
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    with engine.begin() as conn:
        cfg = alembic_config()
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    yield engine


@pytest.fixture
def db_session(migrated_engine):
    """Session bound to an outer transaction that is rolled back after the test.

    Endpoint commits only release savepoints, so nothing leaks between tests.
    """
    connection = migrated_engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def anon_client(db_session):
    """Unauthenticated client (https base URL so Secure cookies round-trip)."""
    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        # Not used as a context manager: lifespan (startup work) is not run.
        yield TestClient(app, base_url="https://testserver")
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def client(anon_client):
    """Client logged in through the real login endpoint."""
    resp = anon_client.post(
        "/api/auth/login", json={"username": TEST_USERNAME, "password": TEST_PASSWORD}
    )
    assert resp.status_code == 200, resp.text
    return anon_client


@pytest.fixture
def category_version(db_session):
    """A current category version with limits A-K (services = goods)."""
    version = MonotributoCategoryVersion(
        id=str(uuid.uuid4()),
        name="test-v1",
        valid_from="2025-01-01",
        valid_to=None,
        created_at=datetime.now(timezone.utc),
    )
    db_session.add(version)
    for i, letter in enumerate("ABCDEFGHIJK", start=1):
        limit = Decimal(i * 10_000_000)
        db_session.add(MonotributoCategoryLimit(
            id=str(uuid.uuid4()),
            version_id=version.id,
            category_letter=letter,
            annual_income_limit_services=limit,
            annual_income_limit_goods=limit,
            created_at=datetime.now(timezone.utc),
        ))
    db_session.commit()
    return version


def minimal_pdf(text_line: str = "Tevildo test invoice") -> bytes:
    """A tiny valid single-page PDF (no real invoice data)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text_line}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
