"""
Reference dollar rate (services/fx_reference.py, GET /api/fx/usd).

Providers are stubbed at the HTTP boundary with recorded payloads
(tests/fixtures/dolarapi_bolsa.json, argentinadatos_bolsa.json): no network.
"""
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
import requests
from sqlalchemy import func, select

from app.models import FxReferenceRate
from app.services.fx_reference import (
    MEP,
    REFRESH_INTERVAL,
    ArgentinaDatosProvider,
    DolarApiProvider,
    FxQuoteError,
    Quote,
    RefreshMemo,
    get_usd_reference,
)

from tests.conftest import FIXTURES_DIR

# Just after both recorded quotes (dolarapi: 2026-12-14 14:01 UTC)
NOW = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, text: str, status: int = 200) -> None:
        self.text = text
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")

    def json(self, **kwargs):
        return json.loads(self.text, **kwargs)


def http_returning(text: str, status: int = 200):
    calls: list[str] = []

    def _get(url: str, timeout: float) -> FakeResponse:
        calls.append(url)
        return FakeResponse(text, status)

    _get.calls = calls  # type: ignore[attr-defined]
    return _get


def http_failing():
    def _get(url: str, timeout: float) -> FakeResponse:
        raise requests.ConnectionError("connection reset")

    return _get


def fixture_text(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


class StubProvider:
    """A provider that returns a fixed quote (or fails) and counts its calls."""

    def __init__(self, name: str, quote: Quote | None) -> None:
        self.name = name
        self.quote = quote
        self.calls = 0

    def fetch_mep(self, now: datetime) -> Quote:
        self.calls += 1
        if self.quote is None:
            raise requests.ConnectionError("down")
        return self.quote


def quote(sell: str, quoted_at: datetime = datetime(2026, 12, 14, 14, 1), source: str = "dolarapi") -> Quote:
    return Quote(source=source, quoted_at=quoted_at, buy=Decimal(sell), sell=Decimal(sell))


def stored_count(db) -> int:
    return db.scalar(select(func.count()).select_from(FxReferenceRate))


def add_row(db, sell: str, fetched_at: datetime, quoted_at: datetime | None = None) -> FxReferenceRate:
    row = FxReferenceRate(
        id=str(uuid.uuid4()), kind=MEP, source="dolarapi",
        quoted_at=quoted_at or fetched_at, buy=Decimal(sell), sell=Decimal(sell), fetched_at=fetched_at,
    )
    db.add(row)
    db.commit()
    return row


NAIVE_NOW = NOW.replace(tzinfo=None)


# --- Parsing the providers' payloads ---------------------------------------

def test_dolarapi_payload():
    provider = DolarApiProvider(http_returning(fixture_text("dolarapi_bolsa.json")))
    parsed = provider.fetch_mep(NOW)
    assert parsed == Quote(
        source="dolarapi", quoted_at=datetime(2026, 12, 14, 14, 1),
        buy=Decimal("1664.4"), sell=Decimal("1664.4"),
    )


def test_argentinadatos_payload_uses_the_last_day():
    provider = ArgentinaDatosProvider(http_returning(fixture_text("argentinadatos_bolsa.json")))
    parsed = provider.fetch_mep(NOW)
    # 2026-12-14 00:00 in Buenos Aires is 03:00 UTC
    assert parsed.quoted_at == datetime(2026, 12, 14, 3, 0)
    assert (parsed.buy, parsed.sell) == (Decimal("1650.8"), Decimal("1665.4"))


def test_amounts_are_exact_decimals():
    payload = '{"casa": "bolsa", "compra": 1664.41, "venta": 1664.43, "fechaActualizacion": "2026-12-14T14:01:00Z"}'
    parsed = DolarApiProvider(http_returning(payload)).fetch_mep(NOW)
    assert parsed.sell == Decimal("1664.43")


@pytest.mark.parametrize(
    "payload",
    [
        {"casa": "bolsa", "compra": 0, "venta": 0, "fechaActualizacion": "2026-12-14T14:01:00Z"},
        {"casa": "bolsa", "compra": -5, "venta": 1664, "fechaActualizacion": "2026-12-14T14:01:00Z"},
        {"casa": "bolsa", "compra": 1664, "venta": 99999999, "fechaActualizacion": "2026-12-14T14:01:00Z"},
        {"casa": "bolsa", "compra": "abc", "venta": 1664, "fechaActualizacion": "2026-12-14T14:01:00Z"},
        {"casa": "oficial", "compra": 1605, "venta": 1655, "fechaActualizacion": "2026-12-14T14:01:00Z"},
        {"casa": "bolsa", "compra": 1664, "venta": 1664, "fechaActualizacion": "2026-12-15T14:01:00Z"},
        {"casa": "bolsa", "compra": 1664, "venta": 1664, "fechaActualizacion": "2026-12-14T14:01:00"},
        {"casa": "bolsa", "compra": 1664, "venta": 1664},
        [],
    ],
    ids=["zero", "negative", "absurd", "not-a-number", "wrong-casa", "future", "no-timezone", "no-date", "list"],
)
def test_dolarapi_rejects_unusable_payloads(payload):
    provider = DolarApiProvider(http_returning(json.dumps(payload)))
    with pytest.raises(ValueError):  # FxQuoteError and pydantic's ValidationError both are
        provider.fetch_mep(NOW)


@pytest.mark.parametrize(
    "payload",
    [[], {}, [{"casa": "bolsa", "compra": 1, "venta": 1665}, {"casa": "bolsa"}], [{"casa": "blue", "compra": 1, "venta": 2, "fecha": "2026-12-14"}]],
    ids=["empty", "object", "incomplete", "wrong-casa"],
)
def test_argentinadatos_rejects_unusable_payloads(payload):
    provider = ArgentinaDatosProvider(http_returning(json.dumps(payload)))
    with pytest.raises(ValueError):
        provider.fetch_mep(NOW)


def test_http_errors_raise():
    with pytest.raises(requests.HTTPError):
        DolarApiProvider(http_returning("{}", status=503)).fetch_mep(NOW)


def test_future_check_allows_small_clock_skew():
    payload = {"casa": "bolsa", "compra": 1664, "venta": 1664, "fechaActualizacion": "2026-12-14T15:05:00Z"}
    assert DolarApiProvider(http_returning(json.dumps(payload))).fetch_mep(NOW).sell == Decimal("1664")


def test_quote_error_is_a_value_error():
    assert issubclass(FxQuoteError, ValueError)


# --- Choosing, storing and reusing quotes ----------------------------------

def test_empty_table_and_no_fetch_returns_none(db_session):
    assert get_usd_reference(db_session, fetch_enabled=False, now=NOW, memo=RefreshMemo()) is None


def test_fetches_and_stores_a_new_quote(db_session):
    provider = StubProvider("dolarapi", quote("1664.40"))
    ref = get_usd_reference(db_session, fetch_enabled=True, now=NOW, providers=[provider], memo=RefreshMemo())
    assert ref is not None
    assert (ref.rate, ref.source, ref.stale) == (Decimal("1664.4000"), "dolarapi", False)
    assert ref.fetched_at == NAIVE_NOW
    assert ref.quote_date.isoformat() == "2026-12-14"
    assert stored_count(db_session) == 1


def test_fresh_quote_is_reused_without_asking(db_session):
    add_row(db_session, "1600", fetched_at=NAIVE_NOW - REFRESH_INTERVAL + timedelta(minutes=1))
    provider = StubProvider("dolarapi", quote("1700"))
    ref = get_usd_reference(db_session, fetch_enabled=True, now=NOW, providers=[provider], memo=RefreshMemo())
    assert provider.calls == 0
    assert (ref.rate, ref.stale) == (Decimal("1600.0000"), False)


def test_old_quote_is_refreshed(db_session):
    add_row(db_session, "1600", fetched_at=NAIVE_NOW - REFRESH_INTERVAL, quoted_at=datetime(2026, 12, 13, 14, 0))
    provider = StubProvider("dolarapi", quote("1664.40"))
    ref = get_usd_reference(db_session, fetch_enabled=True, now=NOW, providers=[provider], memo=RefreshMemo())
    assert provider.calls == 1
    assert ref.rate == Decimal("1664.4000")
    assert stored_count(db_session) == 2  # append-only: the old quote stays


def test_falls_back_to_the_second_provider(db_session):
    first = StubProvider("dolarapi", None)
    second = StubProvider("argentinadatos", quote("1665.40", source="argentinadatos"))
    ref = get_usd_reference(db_session, fetch_enabled=True, now=NOW, providers=[first, second], memo=RefreshMemo())
    assert (first.calls, second.calls) == (1, 1)
    assert ref.source == "argentinadatos"


def test_providers_down_serves_the_last_quote_as_stale(db_session):
    add_row(db_session, "1600", fetched_at=NAIVE_NOW - timedelta(days=2))
    providers = [StubProvider("dolarapi", None), StubProvider("argentinadatos", None)]
    ref = get_usd_reference(db_session, fetch_enabled=True, now=NOW, providers=providers, memo=RefreshMemo())
    assert (ref.rate, ref.stale) == (Decimal("1600.0000"), True)


def test_providers_down_and_nothing_stored_returns_none(db_session):
    providers = [StubProvider("dolarapi", None)]
    assert get_usd_reference(db_session, fetch_enabled=True, now=NOW, providers=providers, memo=RefreshMemo()) is None


def test_fetch_disabled_serves_an_old_quote_as_stale(db_session):
    add_row(db_session, "1600", fetched_at=NAIVE_NOW - timedelta(days=2))
    provider = StubProvider("dolarapi", quote("1700"))
    ref = get_usd_reference(db_session, fetch_enabled=False, now=NOW, providers=[provider], memo=RefreshMemo())
    assert provider.calls == 0
    assert ref.stale is True


def test_unchanged_quote_adds_no_row_and_is_not_asked_again(db_session):
    memo = RefreshMemo()
    same = quote("1664.40")
    provider = StubProvider("dolarapi", same)
    get_usd_reference(db_session, fetch_enabled=True, now=NOW, providers=[provider], memo=memo)

    # An hour later the provider still has the same quote (e.g. a weekend)
    later = NOW + REFRESH_INTERVAL
    get_usd_reference(db_session, fetch_enabled=True, now=later, providers=[provider], memo=memo)
    assert provider.calls == 2
    assert stored_count(db_session) == 1

    # Right after, the memo says the providers were just asked
    ref = get_usd_reference(db_session, fetch_enabled=True, now=later + timedelta(minutes=5), providers=[provider], memo=memo)
    assert provider.calls == 2
    assert ref.stale is False


def test_newest_quote_wins_over_an_older_fallback_quote(db_session):
    # A newer intraday quote is stored; the fallback only knows yesterday's
    add_row(db_session, "1664.40", fetched_at=NAIVE_NOW - timedelta(hours=2), quoted_at=datetime(2026, 12, 14, 14, 1))
    fallback = StubProvider("argentinadatos", quote("1650", quoted_at=datetime(2026, 12, 13, 3, 0), source="argentinadatos"))
    ref = get_usd_reference(db_session, fetch_enabled=True, now=NOW, providers=[fallback], memo=RefreshMemo())
    assert ref.rate == Decimal("1664.4000")


# --- API ---------------------------------------------------------------------

def test_api_returns_the_stored_quote(client, db_session):
    add_row(db_session, "1664.4", fetched_at=datetime.now(timezone.utc).replace(tzinfo=None), quoted_at=datetime(2026, 12, 14, 14, 1))
    resp = client.get("/api/fx/usd")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "kind": "MEP",
        "rate": "1664.4000",
        "source": "dolarapi",
        "quote_date": "2026-12-14",
        "quoted_at": "2026-12-14T14:01:00Z",
        "fetched_at": body["fetched_at"],
        "stale": False,
    }
    assert body["fetched_at"].endswith("Z")


def test_api_without_any_quote_is_503(client):
    resp = client.get("/api/fx/usd")
    assert resp.status_code == 503
    assert resp.json() == {"detail": "No hay cotización del dólar disponible."}
