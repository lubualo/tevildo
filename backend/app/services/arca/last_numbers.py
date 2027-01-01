"""
The last invoice numbers ARCA authorized, per invoice type. Reads only.

Each type is asked about on its own: a problem with one service (no
authorization for it, for example) doesn't hide the other's answer.
"""
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.orm import Session

from app.services.arca import wsfe, wsfex
from app.services.arca.credentials import ArcaCredentials
from app.services.arca.environment import ACTIVE_ENVIRONMENT
from app.services.arca.errors import ArcaError, ArcaRejected
from app.services.arca.request_log import record_calls
from app.services.arca.tickets import forget_ticket, get_ticket
from app.services.arca.transport import ArcaTransport, Service


class InvoiceType(StrEnum):
    C = "C"
    E = "E"


@dataclass(frozen=True)
class _Source:
    service: Service
    last_number: Callable[..., int]
    ticket_refused_code: str  # how the service says the ticket is no good


_SOURCES = {
    InvoiceType.E: _Source(Service.WSFEX, wsfex.last_number, "1000"),
    InvoiceType.C: _Source(Service.WSFE, wsfe.last_number, "600"),
}


@dataclass(frozen=True)
class LastNumber:
    invoice_type: InvoiceType
    number: int | None  # 0: none authorized yet. None: see `error`
    error: ArcaError | None = None


def _ask(
    db: Session, transport: ArcaTransport, credentials: ArcaCredentials, source: _Source, point_of_sale: int
) -> int:
    ticket = get_ticket(db, transport, ACTIVE_ENVIRONMENT, source.service, credentials)
    try:
        return source.last_number(
            transport, ACTIVE_ENVIRONMENT, ticket, credentials.cuit, point_of_sale,
            lambda call: record_calls(db, [call]),
        )
    except ArcaRejected as error:
        if error.code == source.ticket_refused_code:
            forget_ticket(db, ACTIVE_ENVIRONMENT, source.service, ticket)
        raise


def last_numbers(
    db: Session, transport: ArcaTransport, credentials: ArcaCredentials, point_of_sale: int,
    only: InvoiceType | None = None,
) -> list[LastNumber]:
    results = []
    for invoice_type in [only] if only else _SOURCES:
        try:
            number = _ask(db, transport, credentials, _SOURCES[invoice_type], point_of_sale)
            results.append(LastNumber(invoice_type, number))
        except ArcaError as error:
            results.append(LastNumber(invoice_type, None, error))
    return results
