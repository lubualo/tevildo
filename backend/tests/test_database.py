"""Engine settings that must hold behind Neon's pooler (PgBouncer, transaction mode)."""
from urllib.parse import quote

import psycopg
import pytest
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError

from app.database import make_engine
from tests.conftest import TEST_DATABASE_URL

NON_UTC_ZONE = "America/Argentina/Buenos_Aires"


@pytest.fixture
def non_utc_url() -> str:
    """Test database URL whose connections start in a non-UTC timezone."""
    return f"{TEST_DATABASE_URL}?options={quote(f'-c timezone={NON_UTC_ZONE}')}"


def test_fixture_really_starts_in_another_timezone():
    # Guards the test below: without our engine, the session is not UTC.
    url = make_url(TEST_DATABASE_URL)
    with psycopg.connect(
        host=url.host, port=url.port, user=url.username, password=url.password,
        dbname=url.database, options=f"-c timezone={NON_UTC_ZONE}",
    ) as conn:
        assert conn.execute("SHOW TimeZone").fetchone()[0] == NON_UTC_ZONE


def test_sessions_are_pinned_to_utc(non_utc_url):
    engine = make_engine(non_utc_url)
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SHOW TimeZone")).scalar() == "UTC"
    finally:
        engine.dispose()


def test_no_server_side_prepared_statements():
    engine = make_engine(TEST_DATABASE_URL)
    try:
        with engine.connect() as conn:
            assert conn.connection.dbapi_connection.prepare_threshold is None
    finally:
        engine.dispose()


def test_values_never_reach_logs_or_error_messages(caplog):
    """ARCA's access tickets are bound parameters; DEBUG=True echoes every statement."""
    engine = make_engine(TEST_DATABASE_URL, echo=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT CAST(:value AS text)"), {"value": "SECRET"})
            with pytest.raises(DBAPIError) as caught:
                conn.execute(text("SELECT CAST(:value AS text), 1/0"), {"value": "SECRET"})
    finally:
        engine.dispose()
    assert "SELECT CAST" in caplog.text
    assert "SECRET" not in caplog.text and "SECRET" not in str(caught.value)
