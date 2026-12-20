"""
User settings API endpoints.
"""
import uuid
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.settings import UserSettings
from app.services.windows import argentina_today

router = APIRouter(prefix="/api/settings", tags=["settings"])

# Monotributo exists since 1998 (Ley 24.977); earlier dates are typos
EARLIEST_ACTIVITY_START = date(1998, 1, 1)


# Pydantic schemas
class SettingsResponse(BaseModel):
    """User settings response schema."""
    id: str
    company_name: Optional[str] = None
    current_category: Optional[str] = None
    income_type: str
    activity_start_date: Optional[str] = None
    issuer_address: Optional[str] = None
    gross_income_id: Optional[str] = None
    created_at: str
    updated_at: str

    model_config = ConfigDict(from_attributes=True)


class SettingsUpdate(BaseModel):
    """User settings update schema (partial: only the fields sent change)."""
    company_name: Optional[str] = Field(None, max_length=255)
    current_category: Optional[str] = Field(None, pattern="^[A-K]$")
    income_type: Optional[str] = Field(None, pattern="^(services|goods)$")
    # Sending null clears it
    activity_start_date: Optional[date] = None
    # Printed on issued invoices. Sending null or "" clears them
    issuer_address: Optional[str] = Field(None, max_length=300)
    gross_income_id: Optional[str] = Field(None, max_length=50)

    @field_validator("issuer_address", "gross_income_id")
    @classmethod
    def blank_is_none(cls, value: Optional[str]) -> Optional[str]:
        return (value.strip() or None) if value is not None else None

    @field_validator("activity_start_date")
    @classmethod
    def activity_start_in_range(cls, value: Optional[date]) -> Optional[date]:
        if value is not None and not (EARLIEST_ACTIVITY_START <= value <= argentina_today()):
            raise ValueError(f"must be between {EARLIEST_ACTIVITY_START.isoformat()} and today")
        return value


def _response(settings: UserSettings) -> SettingsResponse:
    return SettingsResponse(
        id=settings.id,
        company_name=settings.company_name,
        current_category=settings.current_category,
        income_type=settings.income_type,
        activity_start_date=settings.activity_start_date,
        issuer_address=settings.issuer_address,
        gross_income_id=settings.gross_income_id,
        created_at=settings.created_at.isoformat(),
        updated_at=settings.updated_at.isoformat(),
    )


def _new_settings() -> UserSettings:
    now = datetime.now(timezone.utc)
    return UserSettings(
        id=str(uuid.uuid4()), company_name=None, current_category=None, income_type="services",
        created_at=now, updated_at=now,
    )


@router.get("", response_model=SettingsResponse)
async def get_settings(db: Session = Depends(get_db)):
    """
    Get user settings.

    Single-user app, so this returns the one settings row.
    If no settings exist, creates default settings.
    """
    settings = db.query(UserSettings).first()

    if not settings:
        settings = _new_settings()
        db.add(settings)
        db.commit()
        db.refresh(settings)

    return _response(settings)


@router.put("", response_model=SettingsResponse)
async def update_settings(
    update_data: SettingsUpdate,
    db: Session = Depends(get_db)
):
    """
    Update user settings.

    Only updates fields that are provided (partial update).
    """
    settings = db.query(UserSettings).first()

    if not settings:
        settings = _new_settings()
        db.add(settings)

    if update_data.company_name is not None:
        settings.company_name = update_data.company_name
    if update_data.current_category is not None:
        settings.current_category = update_data.current_category
    if update_data.income_type is not None:
        settings.income_type = update_data.income_type
    if "activity_start_date" in update_data.model_fields_set:
        start = update_data.activity_start_date
        settings.activity_start_date = start.isoformat() if start else None
    for name in ("issuer_address", "gross_income_id"):
        if name in update_data.model_fields_set:
            setattr(settings, name, getattr(update_data, name))

    settings.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(settings)

    return _response(settings)
