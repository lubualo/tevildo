"""
ARCA web services (services/arca): can this server reach them, is it set up to
log in, and which were the last invoice numbers ARCA authorized.
"""
import logging
from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.arca.credentials import ArcaCredentials, CredentialsError, configured_credentials
from app.services.arca.errors import ArcaError, ArcaRejected, ArcaUnavailable
from app.services.arca.health import Health, ServiceHealth, check_arca
from app.services.arca.last_numbers import InvoiceType, last_numbers
from app.services.arca.transport import ArcaTransport, Environment, Outcome, Service
from app.settings import settings

router = APIRouter(prefix="/api/arca", tags=["arca"])
logger = logging.getLogger("tevildo")

MAX_POINT_OF_SALE = 99998  # the highest punto de venta ARCA's services accept

_PROBLEMS = {
    Outcome.ANSWERED: "ARCA respondió, pero avisa que el servicio no está funcionando bien.",
    Outcome.HTTP_ERROR: "ARCA respondió con un error.",
    Outcome.TIMEOUT: "ARCA no respondió a tiempo.",
    Outcome.TLS_ERROR: "No se pudo establecer una conexión segura con ARCA.",
    Outcome.CONNECTION_ERROR: "No se pudo conectar con ARCA.",
}


# Refusals worth explaining; for the rest, ARCA's own words are shown
_REFUSALS = {
    "coe.alreadyAuthenticated": "ARCA ya dio un acceso hace muy poco y todavía no da otro. Esperá unos 10 minutos y probá de nuevo.",
    "coe.notAuthorized": "El certificado no está autorizado para este servicio. Creá la autorización en WSASS.",
    "cms.cert.expired": "El certificado de ARCA está vencido. Hay que crear uno nuevo.",
}


class ArcaServiceCheck(BaseModel):
    environment: Environment
    service: Service
    health: Health
    # What went wrong, in Spanish; null when the service is fine
    problem: str | None
    duration_ms: int


class ArcaCheckResponse(BaseModel):
    # UTC, ISO-8601
    checked_at: str
    checks: list[ArcaServiceCheck]


class CredentialsState(StrEnum):
    MISSING = "missing"
    INVALID = "invalid"
    EXPIRED = "expired"
    READY = "ready"


class ArcaCredentialsResponse(BaseModel):
    state: CredentialsState
    # UTC, ISO-8601; null without a usable certificate
    expires_at: str | None


class LastNumbersRequest(BaseModel):
    point_of_sale: Annotated[int, Field(ge=1, le=MAX_POINT_OF_SALE)]
    # Only this type; null asks about all of them
    invoice_type: InvoiceType | None = None


class LastNumberResponse(BaseModel):
    invoice_type: InvoiceType
    # 0: ARCA has authorized none yet at this punto de venta. Null: see `problem`
    number: int | None
    # What went wrong, in Spanish; null when there is a number
    problem: str | None


class LastNumbersResponse(BaseModel):
    point_of_sale: int
    results: list[LastNumberResponse]


def get_arca_transport() -> ArcaTransport:
    return ArcaTransport()


def _utc_iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def require_enabled() -> None:
    if not settings.arca_enabled:
        raise HTTPException(status_code=503, detail="La conexión con ARCA está desactivada en este servidor.")


def _credentials_state() -> tuple[CredentialsState, ArcaCredentials | None]:
    try:
        credentials = configured_credentials(settings)
    except CredentialsError as error:
        logger.warning("ARCA credentials can't be used: %s", error)
        return CredentialsState.INVALID, None
    if credentials is None:
        return CredentialsState.MISSING, None
    expired = credentials.expires_at <= datetime.now(timezone.utc)
    return (CredentialsState.EXPIRED if expired else CredentialsState.READY), credentials


def ready_credentials() -> ArcaCredentials:
    """The certificate to talk to ARCA with, or 503 when there is no usable one."""
    state, credentials = _credentials_state()
    if state is not CredentialsState.READY or credentials is None:
        raise HTTPException(status_code=503, detail="Falta un certificado de ARCA válido en este servidor.")
    return credentials


def problem_text(error: ArcaError) -> str:
    if isinstance(error, ArcaUnavailable):
        return _PROBLEMS[error.outcome]
    if isinstance(error, ArcaRejected):
        return _REFUSALS.get(error.code, f"ARCA rechazó la consulta: {error.message} (código {error.code})")
    return "ARCA respondió algo que Tevildo no pudo interpretar."


def _to_response(check: ServiceHealth) -> ArcaServiceCheck:
    return ArcaServiceCheck(
        environment=check.environment,
        service=check.service,
        health=check.health,
        problem=None if check.health is Health.OK else _PROBLEMS[check.outcome],
        duration_ms=check.duration_ms,
    )


# Plain `def`: FastAPI runs it in a thread, so the calls to ARCA don't block
# the event loop. POST because every check appends to arca_request_log.
@router.post("/check", response_model=ArcaCheckResponse)
def check_connection(
    db: Session = Depends(get_db), transport: ArcaTransport = Depends(get_arca_transport)
) -> ArcaCheckResponse:
    require_enabled()
    checked_at = datetime.now(timezone.utc)
    checks = check_arca(db, transport)
    return ArcaCheckResponse(
        checked_at=_utc_iso(checked_at),
        checks=[_to_response(check) for check in checks],
    )


@router.get("/credentials", response_model=ArcaCredentialsResponse)
def get_credentials() -> ArcaCredentialsResponse:
    """Whether a certificate is set up, and until when it works. Doesn't call ARCA."""
    state, credentials = _credentials_state()
    return ArcaCredentialsResponse(
        state=state, expires_at=_utc_iso(credentials.expires_at) if credentials else None
    )


# POST: it may log in to ARCA, and every call appends to arca_request_log
@router.post("/last-numbers", response_model=LastNumbersResponse)
def get_last_numbers(
    body: LastNumbersRequest,
    db: Session = Depends(get_db),
    transport: ArcaTransport = Depends(get_arca_transport),
) -> LastNumbersResponse:
    require_enabled()
    credentials = ready_credentials()
    return LastNumbersResponse(
        point_of_sale=body.point_of_sale,
        results=[
            LastNumberResponse(
                invoice_type=result.invoice_type,
                number=result.number,
                problem=problem_text(result.error) if result.error else None,
            )
            for result in last_numbers(db, transport, credentials, body.point_of_sale, body.invoice_type)
        ],
    )
