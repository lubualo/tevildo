"""
Reference dollar rate (dólar MEP) for the ARS/US$ switch. Display only:
see services/fx_reference.py.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.fx_reference import get_usd_reference
from app.settings import settings

router = APIRouter(prefix="/api/fx", tags=["fx"])


class UsdReferenceResponse(BaseModel):
    kind: str
    # ARS per USD, exact decimal string
    rate: str
    source: str
    # The quote's date in Argentina (YYYY-MM-DD)
    quote_date: str
    # UTC, ISO-8601 with offset
    quoted_at: str
    fetched_at: str
    # True when the providers couldn't be reached and an older quote is shown
    stale: bool


def _utc_iso(moment: datetime) -> str:
    return moment.isoformat() + "Z"


# Plain `def`: FastAPI runs it in a thread, so the sync HTTP call to the
# providers doesn't block the event loop.
@router.get("/usd", response_model=UsdReferenceResponse)
def get_usd(db: Session = Depends(get_db)) -> UsdReferenceResponse:
    reference = get_usd_reference(db, fetch_enabled=settings.fx_fetch_enabled)
    if reference is None:
        raise HTTPException(status_code=503, detail="No hay cotización del dólar disponible.")
    return UsdReferenceResponse(
        kind=reference.kind,
        rate=str(reference.rate),
        source=reference.source,
        quote_date=reference.quote_date.isoformat(),
        quoted_at=_utc_iso(reference.quoted_at),
        fetched_at=_utc_iso(reference.fetched_at),
        stale=reference.stale,
    )
