"""
ARCA web services: can this server reach them? (services/arca)
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.arca.health import Health, ServiceHealth, check_arca
from app.services.arca.transport import ArcaTransport, Environment, Outcome, Service
from app.settings import settings

router = APIRouter(prefix="/api/arca", tags=["arca"])

_PROBLEMS = {
    Outcome.ANSWERED: "ARCA respondió, pero avisa que el servicio no está funcionando bien.",
    Outcome.HTTP_ERROR: "ARCA respondió con un error.",
    Outcome.TIMEOUT: "ARCA no respondió a tiempo.",
    Outcome.TLS_ERROR: "No se pudo establecer una conexión segura con ARCA.",
    Outcome.CONNECTION_ERROR: "No se pudo conectar con ARCA.",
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


def get_arca_transport() -> ArcaTransport:
    return ArcaTransport()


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
    if not settings.arca_enabled:
        raise HTTPException(status_code=503, detail="La conexión con ARCA está desactivada en este servidor.")
    checked_at = datetime.now(timezone.utc)
    checks = check_arca(db, transport)
    return ArcaCheckResponse(
        checked_at=checked_at.isoformat().replace("+00:00", "Z"),
        checks=[_to_response(check) for check in checks],
    )
