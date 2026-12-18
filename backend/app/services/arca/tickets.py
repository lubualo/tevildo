"""
The current access ticket of each ARCA service (`arca_access_ticket`).

A ticket is asked for only when there is none usable, and by one function at a
time: WSAA refuses a second request made too soon after the first, so two
functions asking at once would leave one of them without a ticket.
"""
import uuid
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives import hashes
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.arca_access_ticket import ArcaAccessTicket
from app.services.arca.credentials import ArcaCredentials
from app.services.arca.errors import ArcaError
from app.services.arca.request_log import add_call
from app.services.arca.transport import ArcaTransport, Environment, Service
from app.services.arca.wsaa import AccessTicket, login

# A ticket this close to expiring isn't used: it could expire on the way
EXPIRY_MARGIN = timedelta(minutes=5)
# How long WSAA may refuse to give another ticket after the last one
# (homologación; production waits less)
RENEWAL_WAIT = timedelta(minutes=10)


def _fingerprint(credentials: ArcaCredentials) -> str:
    return credentials.certificate.fingerprint(hashes.SHA256()).hex()


def _usable_ticket(
    db: Session, environment: Environment, service: Service, fingerprint: str, now: datetime
) -> AccessTicket | None:
    row = db.execute(
        select(
            ArcaAccessTicket.token, ArcaAccessTicket.sign, ArcaAccessTicket.generated_at, ArcaAccessTicket.expires_at
        ).where(
            ArcaAccessTicket.environment == environment.value,
            ArcaAccessTicket.service == service.value,
            # A ticket obtained with another certificate may be for another CUIT
            ArcaAccessTicket.certificate_sha256 == fingerprint,
            ArcaAccessTicket.expires_at > now.astimezone(timezone.utc).replace(tzinfo=None) + EXPIRY_MARGIN,
        )
    ).one_or_none()
    return AccessTicket(*row) if row else None


def _save(db: Session, environment: Environment, service: Service, fingerprint: str, ticket: AccessTicket) -> None:
    values = {
        "certificate_sha256": fingerprint,
        "token": ticket.token,
        "sign": ticket.sign,
        "generated_at": ticket.generated_at,
        "expires_at": ticket.expires_at,
    }
    db.execute(
        insert(ArcaAccessTicket)
        .values(id=str(uuid.uuid4()), environment=environment.value, service=service.value, **values)
        .on_conflict_do_update(constraint="uq_arca_access_ticket_service", set_=values)
    )


def get_ticket(
    db: Session,
    transport: ArcaTransport,
    environment: Environment,
    service: Service,
    credentials: ArcaCredentials,
    now: datetime | None = None,
) -> AccessTicket:
    """The stored ticket while it lasts, or a new one. Raises ArcaError if WSAA gives none."""
    now = now or datetime.now(timezone.utc)
    fingerprint = _fingerprint(credentials)
    ticket = _usable_ticket(db, environment, service, fingerprint, now)
    if ticket:
        return ticket

    # Held until this transaction ends. Transaction-level because Neon's pooler
    # may give the next transaction another connection.
    lock_name = f"arca_access_ticket:{environment.value}:{service.value}"
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock_name, 0))))
    # Whoever held the lock before may have just saved one
    ticket = _usable_ticket(db, environment, service, fingerprint, now)
    if ticket is None:
        try:
            # add_call doesn't commit: a commit here would release the lock before the ticket is saved
            ticket = login(transport, environment, service, credentials, lambda call: add_call(db, call), now)
        except ArcaError:
            db.commit()  # keeps the log of the failed call
            raise
        _save(db, environment, service, fingerprint, ticket)
    db.commit()
    return ticket


def forget_ticket(
    db: Session, environment: Environment, service: Service, ticket: AccessTicket, now: datetime | None = None
) -> None:
    """
    Drop a ticket its service refused, so the next question logs in again.

    A recent one is kept: WSAA wouldn't give another yet, and its "already
    authenticated" would hide the service's own explanation.
    """
    now = now or datetime.now(timezone.utc)
    if now.astimezone(timezone.utc).replace(tzinfo=None) - ticket.generated_at < RENEWAL_WAIT:
        return
    db.execute(
        delete(ArcaAccessTicket).where(
            ArcaAccessTicket.environment == environment.value,
            ArcaAccessTicket.service == service.value,
            ArcaAccessTicket.token == ticket.token,
        )
    )
    db.commit()
