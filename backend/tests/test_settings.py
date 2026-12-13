"""Settings: database URLs as hosting providers (Neon) hand them out."""
import pytest

from app.settings import Settings, normalize_postgres_url

NEON_QUERY = "?sslmode=require&channel_binding=require"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgres://u:p@host/db", "postgresql+psycopg://u:p@host/db"),
        ("postgresql://u:p@host/db", "postgresql+psycopg://u:p@host/db"),
        (f"postgresql://u:p@ep-x-pooler.sa-east-1.aws.neon.tech/db{NEON_QUERY}",
         f"postgresql+psycopg://u:p@ep-x-pooler.sa-east-1.aws.neon.tech/db{NEON_QUERY}"),
        ("postgresql+psycopg://u:p@host:5432/db", "postgresql+psycopg://u:p@host:5432/db"),
        ("sqlite:///file.db", "sqlite:///file.db"),
    ],
)
def test_normalize_postgres_url(url, expected):
    assert normalize_postgres_url(url) == expected


def _settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def test_database_urls_are_normalized(monkeypatch):
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)
    s = _settings(
        database_url=f"postgresql://u:p@ep-x-pooler.neon.tech/db{NEON_QUERY}",
        database_url_unpooled=f"postgres://u:p@ep-x.neon.tech/db{NEON_QUERY}",
    )
    assert s.database_url == f"postgresql+psycopg://u:p@ep-x-pooler.neon.tech/db{NEON_QUERY}"
    assert s.database_url_unpooled == f"postgresql+psycopg://u:p@ep-x.neon.tech/db{NEON_QUERY}"


def test_admin_url_prefers_the_direct_connection(monkeypatch):
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)
    pooled = "postgresql+psycopg://u:p@pooler/db"
    direct = "postgresql+psycopg://u:p@direct/db"
    assert _settings(database_url=pooled, database_url_unpooled=direct).admin_database_url == direct


@pytest.mark.parametrize("unset", [None, "", "   "])
def test_admin_url_falls_back_to_database_url(monkeypatch, unset):
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)
    s = _settings(database_url="postgresql+psycopg://u:p@local/db", database_url_unpooled=unset)
    assert s.database_url_unpooled is None
    assert s.admin_database_url == "postgresql+psycopg://u:p@local/db"


HASH = "$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA"


@pytest.mark.parametrize("pasted", [HASH, f"'{HASH}'", f'"{HASH}"', f"  '{HASH}' \n"])
def test_login_values_survive_pasting_with_quotes(pasted):
    """make auth-setup prints quoted values for .env; dashboards keep the quotes verbatim."""
    s = _settings(database_url="postgresql+psycopg://u:p@local/db",
                  tevildo_username=" 'lucas.bualo' ", tevildo_password_hash=pasted, session_secret="'" + "s" * 48 + "'")
    assert s.tevildo_username == "lucas.bualo"
    assert s.tevildo_password_hash.get_secret_value() == HASH
    assert s.session_secret.get_secret_value() == "s" * 48


@pytest.mark.parametrize("blank", ["", "  ", "''", '" "'])
def test_blank_login_values_count_as_missing(blank):
    s = _settings(database_url="postgresql+psycopg://u:p@local/db", tevildo_password_hash=blank)
    assert s.tevildo_password_hash is None


def test_mismatched_quotes_are_kept():
    s = _settings(database_url="postgresql+psycopg://u:p@local/db", tevildo_password_hash=f"'{HASH}")
    assert s.tevildo_password_hash.get_secret_value() == f"'{HASH}"
