"""
What ARCA answered to "authorize this invoice" and "do you have this invoice",
in the same shape for WSFEv1 (Factura C) and WSFEXv1 (Factura E).

The verdict is deliberately pessimistic: anything that isn't a clear approval
or a clear refusal is UNKNOWN, because only ARCA can then say whether the
invoice exists (services/arca/issuance.py resolves it by asking).
"""
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any

from zeep.helpers import serialize_object

from app.services.arca.errors import ArcaError, ArcaRejected, ArcaUnavailable

# Both services report their own infrastructure failures as error codes (WSFEv1
# manual v4.8 and WSFEXv1 v3.1.1: 500 application, 501 database, 502/505
# authorizer with an active transaction). The request may or may not have been
# processed, so they make the result unknown, not a refusal.
INTERNAL_ERROR_CODES = frozenset({"500", "501", "502", "505"})
# How long to wait for an authorization: a slow ARCA mustn't look like no answer
ISSUE_READ_TIMEOUT_SECONDS = 60
APPROVED = "A"
REJECTED = "R"


class Verdict(StrEnum):
    AUTHORIZED = "authorized"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ArcaMessage:
    code: str
    message: str


@dataclass(frozen=True)
class AuthorizeAnswer:
    verdict: Verdict
    cae: str | None = None
    cae_due_date: date | None = None
    observations: tuple[ArcaMessage, ...] = ()  # ARCA's remarks on an approved or refused invoice
    errors: tuple[ArcaMessage, ...] = ()  # why it was refused, or what made it unknown
    raw: dict = field(default_factory=dict)  # ARCA's answer as JSON-ready data
    ticket_refused: bool = False  # the access ticket was no good: forget it

    @property
    def first_problem(self) -> ArcaMessage | None:
        return next(iter(self.errors or self.observations), None)


@dataclass(frozen=True)
class FoundInvoice:
    """An invoice ARCA has, reduced to what Tevildo compares with what it sent."""
    fields: dict[str, str]  # normalized: dates ISO, amounts as plain decimals
    # Which invoice it is and whose (type, number, client): compared only by the
    # read-back of an authorized invoice, never to decide an unknown result
    identity: dict[str, str]
    cae: str | None
    cae_due_date: date | None
    raw: dict


def as_data(result: Any) -> dict:
    """zeep's answer as plain JSON-ready data (Decimals and dates as strings)."""
    return json.loads(json.dumps(serialize_object(result, dict), default=str))


def arca_date(value: str | None) -> date | None:
    """'20261231' -> date; ARCA sends empty or 'NULL' for no date."""
    if not value or not value.strip().isdigit():
        return None
    value = value.strip()
    return date(int(value[:4]), int(value[4:6]), int(value[6:8]))


def to_arca_date(day: date) -> str:
    return day.strftime("%Y%m%d")


def unknown_from(error: ArcaError) -> AuthorizeAnswer:
    """No usable answer to an authorization: the invoice may or may not exist."""
    if isinstance(error, ArcaUnavailable):
        problem = ArcaMessage(error.outcome.value, "ARCA no respondió o respondió con un error del servidor.")
    elif isinstance(error, ArcaRejected):  # a SOAP fault: can't tell whether ARCA processed the request
        problem = ArcaMessage(error.code, error.message)
    else:
        problem = ArcaMessage("unexpected_answer", "ARCA respondió algo que Tevildo no pudo interpretar.")
    return AuthorizeAnswer(Verdict.UNKNOWN, errors=(problem,))


def comparable(**values) -> dict[str, str]:
    """A field from what was sent and the same field from what ARCA has, as the same text."""
    def text(value) -> str:
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, (Decimal, float)):
            return f"{Decimal(str(value)).normalize():f}"  # 100.00 and 100 compare equal
        return str(value).strip() if value is not None else ""
    return {name: text(value) for name, value in values.items()}
