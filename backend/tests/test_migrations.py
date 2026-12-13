"""The committed Alembic chain must build exactly the schema the models describe."""
from alembic.migration import MigrationContext
from alembic.autogenerate import compare_metadata
from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.database import Base
from tests.conftest import alembic_config


def test_migrations_reach_head(migrated_engine):
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    with migrated_engine.connect() as conn:
        current = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert current == head


def test_models_match_migrated_schema(migrated_engine):
    with migrated_engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], f"Models and migrations differ; generate a new migration: {diff}"
