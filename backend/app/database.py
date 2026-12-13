"""
Database connection and session management.

The engine is built from settings.database_url (Postgres in every environment).
SQLite is still supported by make_engine() because the one-time copy script
(scripts/copy_sqlite_to_postgres.py) reads the legacy app.db.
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

    return create_engine(
        url,
        echo=echo,
        pool_pre_ping=True,
        # DateTime columns are timezone-naive and hold UTC: pin the session
        # timezone so aware datetimes are always converted to UTC on write.
        connect_args={"options": "-c timezone=UTC"},
    )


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
