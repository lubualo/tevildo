"""
Reference dollar rate (dólar MEP) for showing ARS amounts as US$.

Display only (decided by the user 2026-12-14): US$ = ARS ÷ the latest stored
MEP quote. It never feeds invoices, FX snapshots (each invoice keeps the rate
it was issued with), Monotributo windows or exports.

Quotes come from community APIs: BCRA's own API wasn't reachable when this
was built. dolarapi.com is asked first, ArgentinaDatos second. Every quote
used is stored append-only in `fx_reference_rate`, so a US$ figure can always
be traced back to its quote, and the last stored quote keeps working while
both providers are down (reported as stale).
"""
import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal, Protocol

import requests
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.fx_reference_rate import FxReferenceRate
from app.services.windows import ARGENTINA_TZ

logger = logging.getLogger(__name__)

MEP = "MEP"
# How long a stored quote is used before asking the providers again
REFRESH_INTERVAL = timedelta(minutes=60)
REQUEST_TIMEOUT_SECONDS = 5
# Sanity bounds for ARS per USD: outside them the provider sent garbage
MIN_PLAUSIBLE_RATE = Decimal("1")
MAX_PLAUSIBLE_RATE = Decimal("1000000")
# Provider clocks may run slightly ahead of ours
MAX_CLOCK_SKEW = timedelta(minutes=10)


class FxQuoteError(ValueError):
    """A provider answered, but not with a usable MEP quote."""


@dataclass(frozen=True)
class Quote:
    source: str
    quoted_at: datetime  # naive UTC
    buy: Decimal
    sell: Decimal


@dataclass(frozen=True)
class UsdReference:
    """The quote US$ figures are computed with (`rate` = ARS per USD)."""
    kind: str
    rate: Decimal
    buy: Decimal
    sell: Decimal
    source: str
    quoted_at: datetime  # naive UTC
    fetched_at: datetime  # naive UTC
    stale: bool

    @property
    def quote_date(self) -> date:
        """The quote's date in Argentina."""
        return self.quoted_at.replace(tzinfo=timezone.utc).astimezone(ARGENTINA_TZ).date()


class FxProvider(Protocol):
    name: str

    def fetch_mep(self, now: datetime) -> Quote: ...


HttpGet = Callable[..., requests.Response]


class _DolarApiQuote(BaseModel):
    casa: Literal["bolsa"]
    compra: Decimal
    venta: Decimal
    fechaActualizacion: datetime


class _ArgentinaDatosQuote(BaseModel):
    casa: Literal["bolsa"]
    compra: Decimal
    venta: Decimal
    fecha: date


def _naive_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise FxQuoteError("quote timestamp has no timezone")
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def _checked(source: str, quoted_at: datetime, buy: Decimal, sell: Decimal, now: datetime) -> Quote:
    for value in (buy, sell):
        if not value.is_finite() or not MIN_PLAUSIBLE_RATE <= value <= MAX_PLAUSIBLE_RATE:
            raise FxQuoteError("quote value out of range")
    if quoted_at > _naive_utc(now) + MAX_CLOCK_SKEW:
        raise FxQuoteError("quote dated in the future")
    return Quote(source=source, quoted_at=quoted_at, buy=buy, sell=sell)


class DolarApiProvider:
    """dolarapi.com: the latest MEP ("bolsa") quote, with its update time."""
    name = "dolarapi"
    URL = "https://dolarapi.com/v1/dolares/bolsa"

    def __init__(self, http_get: HttpGet = requests.get) -> None:
        self._get = http_get

    def parse(self, payload: Any, now: datetime) -> Quote:
        data = _DolarApiQuote.model_validate(payload)
        return _checked(self.name, _naive_utc(data.fechaActualizacion), data.compra, data.venta, now)

    def fetch_mep(self, now: datetime) -> Quote:
        response = self._get(self.URL, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        return self.parse(response.json(parse_float=Decimal), now)


class ArgentinaDatosProvider:
    """ArgentinaDatos: daily MEP ("bolsa") history; the last day is used."""
    name = "argentinadatos"
    URL = "https://api.argentinadatos.com/v1/cotizaciones/dolares/bolsa"

    def __init__(self, http_get: HttpGet = requests.get) -> None:
        self._get = http_get

    def parse(self, payload: Any, now: datetime) -> Quote:
        if not isinstance(payload, list) or not payload:
            raise FxQuoteError("empty quote history")
        latest = max((_ArgentinaDatosQuote.model_validate(item) for item in payload), key=lambda q: q.fecha)
        # Daily quotes carry no time: dated at the start of that day in Argentina
        quoted_at = _naive_utc(datetime.combine(latest.fecha, time.min, tzinfo=ARGENTINA_TZ))
        return _checked(self.name, quoted_at, latest.compra, latest.venta, now)

    def fetch_mep(self, now: datetime) -> Quote:
        response = self._get(self.URL, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        return self.parse(response.json(parse_float=Decimal), now)


DEFAULT_PROVIDERS: tuple[FxProvider, ...] = (DolarApiProvider(), ArgentinaDatosProvider())


class RefreshMemo:
    """
    When the providers were last asked successfully, in this process.

    A quote that hasn't changed (weekends, holidays) adds no row, so the
    stored rows alone can't tell that the providers were just asked; without
    this, every request would ask again until the quote changes.
    """

    def __init__(self) -> None:
        self.last_checked: datetime | None = None


DEFAULT_MEMO = RefreshMemo()


def _latest(db: Session) -> FxReferenceRate | None:
    return db.scalars(
        select(FxReferenceRate)
        .where(FxReferenceRate.kind == MEP)
        .order_by(FxReferenceRate.quoted_at.desc(), FxReferenceRate.fetched_at.desc())
        .limit(1)
    ).first()


def _store(db: Session, quote: Quote, fetched_at: datetime) -> None:
    """Append the quote; an already stored quote is left as it is."""
    statement = insert(FxReferenceRate).values(
        id=str(uuid.uuid4()),
        kind=MEP,
        source=quote.source,
        quoted_at=quote.quoted_at,
        buy=quote.buy,
        sell=quote.sell,
        fetched_at=fetched_at,
    ).on_conflict_do_nothing(constraint="uq_fx_reference_quote")
    db.execute(statement)
    db.commit()


def _reference(row: FxReferenceRate, stale: bool) -> UsdReference:
    return UsdReference(
        kind=row.kind,
        rate=row.sell,
        buy=row.buy,
        sell=row.sell,
        source=row.source,
        quoted_at=row.quoted_at,
        fetched_at=row.fetched_at,
        stale=stale,
    )


def _fetch_first(providers: Sequence[FxProvider], now: datetime) -> Quote | None:
    for provider in providers:
        try:
            return provider.fetch_mep(now)
        except (requests.RequestException, ValueError, ValidationError) as exc:
            # Type only: messages may carry URLs or payload fragments
            logger.warning("FX provider %s failed: %s", provider.name, type(exc).__name__)
    return None


def get_usd_reference(
    db: Session,
    *,
    fetch_enabled: bool,
    now: datetime | None = None,
    providers: Sequence[FxProvider] = DEFAULT_PROVIDERS,
    memo: RefreshMemo = DEFAULT_MEMO,
) -> UsdReference | None:
    """
    The MEP quote to show US$ with: the stored one while it is fresh, else a
    new one from the providers. With both providers down, the last stored
    quote is returned as stale; with nothing stored, None.
    """
    now = now or datetime.now(timezone.utc)
    now_naive = _naive_utc(now)
    latest = _latest(db)

    checked = max(filter(None, (latest.fetched_at if latest else None, memo.last_checked)), default=None)
    if latest is not None and checked is not None and now_naive - checked < REFRESH_INTERVAL:
        return _reference(latest, stale=False)

    if fetch_enabled:
        quote = _fetch_first(providers, now)
        if quote is not None:
            _store(db, quote, now_naive)
            memo.last_checked = now_naive
            # The newest stored quote: the one just fetched, unless an older
            # provider timestamp lost to a newer quote already stored
            return _reference(_latest(db), stale=False)

    return _reference(latest, stale=True) if latest is not None else None
