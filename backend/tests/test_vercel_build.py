"""Migrations in the Vercel build (scripts/vercel_build.py)."""
import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.settings import settings
from scripts import vercel_build
from scripts.vercel_build import MIGRATION_LOCK_KEY, BuildError, deploy_environment, migrate
from tests.conftest import alembic_config


# --- Which builds may migrate -------------------------------------------------

@pytest.mark.parametrize("vercel_env", ["production", "preview"])
def test_vercel_deploy_builds_migrate(vercel_env):
    assert deploy_environment({"VERCEL": "1", "VERCEL_ENV": vercel_env}) == vercel_env


@pytest.mark.parametrize(
    "env",
    [
        {},  # a local run
        {"VERCEL_ENV": "production"},  # not on Vercel
        {"VERCEL": "1"},
        {"VERCEL": "1", "VERCEL_ENV": "development"},
        {"VERCEL": "1", "VERCEL_ENV": "staging"},
    ],
)
def test_other_builds_are_refused(env):
    with pytest.raises(BuildError):
        deploy_environment(env)


def test_main_refuses_without_direct_connection(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "preview")
    monkeypatch.setattr(settings, "database_url_unpooled", None)
    monkeypatch.setattr(vercel_build, "migrate", lambda engine: pytest.fail("must not migrate"))
    assert vercel_build.main() == 1


def test_main_refuses_outside_vercel(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(vercel_build, "migrate", lambda engine: pytest.fail("must not migrate"))
    assert vercel_build.main() == 1


# --- Migrating (against tevildo_test, already at head) ----------------------

def _lock_is_free(engine) -> bool:
    """Try the migration lock from another session (and release it if taken)."""
    with engine.connect() as other:
        taken = other.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": MIGRATION_LOCK_KEY}).scalar()
        if taken:
            other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": MIGRATION_LOCK_KEY})
        other.commit()
    return taken


def test_migrate_at_head_is_a_no_op(migrated_engine):
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    assert migrate(migrated_engine) == (head, head)
    assert _lock_is_free(migrated_engine)


def test_upgrade_runs_under_the_migration_lock(migrated_engine, monkeypatch):
    seen = {}

    def fake_upgrade(cfg, revision):
        assert revision == "head"
        assert cfg.attributes["connection"] is not None
        seen["lock_free_during_upgrade"] = _lock_is_free(migrated_engine)

    monkeypatch.setattr(vercel_build.command, "upgrade", fake_upgrade)
    migrate(migrated_engine)
    assert seen == {"lock_free_during_upgrade": False}
    assert _lock_is_free(migrated_engine)


def test_failed_migration_releases_the_lock(migrated_engine, monkeypatch):
    def broken_upgrade(cfg, revision):
        raise RuntimeError("migration failed")

    monkeypatch.setattr(vercel_build.command, "upgrade", broken_upgrade)
    with pytest.raises(RuntimeError):
        migrate(migrated_engine)
    assert _lock_is_free(migrated_engine)
