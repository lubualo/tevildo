"""
Database connection and session management.

The engine is built from settings.database_url (Postgres in every environment).
SQLite is still supported by make_engine() because the copy script
(scripts/copy_data.py) can read the legacy app.db.
"""
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import declarative_base, sessionmaker

from app.settings import settings


def make_engine(url: str, echo: bool = False) -> Engine:
    """Create an engine with the dialect-specific settings Tevildo relies on."""
    if url.startswith("sqlite"):
        engine = create_engine(url, echo=echo)

        # SQLite has foreign keys disabled by default - enable them per connection.
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_conn, connection_record):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine

    engine = create_engine(
        url,
        echo=echo,
        # Detects connections dropped while Neon scaled to zero.
        pool_pre_ping=True,
        # Never put values in logs or error messages: some are credentials
        # (arca_access_ticket), the rest is financial data.
        hide_parameters=True,
        # No server-side prepared statements: Neon's pooler (PgBouncer in
        # transaction mode) may hand each transaction a different server
        # connection. Irrelevant for performance at single-user volume.
        connect_args={"prepare_threshold": None},
    )

    @event.listens_for(engine, "connect")
    def _set_utc(dbapi_conn, connection_record):
        # DateTime columns are timezone-naive and hold UTC: pin the session
        # timezone so aware datetimes are always converted to UTC on write.
        # A SET (not a startup "options" parameter, which PgBouncer rejects);
        # TimeZone is a parameter PgBouncer tracks and restores per client.
        with dbapi_conn.cursor() as cursor:
            cursor.execute("SET TIME ZONE 'UTC'")
        dbapi_conn.commit()

    return engine


engine = make_engine(settings.database_url, echo=settings.debug)

# Session factory for database transactions
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


# Base class for all ORM models
Base = declarative_base()


# Dependency for FastAPI routes to get database sessions
def get_db():
    """
    FastAPI dependency that provides a database session.

    Yields a session and ensures it's closed after the request.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
