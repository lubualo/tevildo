"""
Monotributo API endpoints.
"""
import logging
import uuid
from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.monotributo import MonotributoCategoryVersion, MonotributoCategoryLimit
from app.models.settings import UserSettings
from app.services.arca_scraper import ARCAScraper
from app.services.monotributo_status import CATEGORY_LETTERS, load_status, status_to_json
from app.services.windows import argentina_today

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/monotributo", tags=["monotributo"])


@router.get("/categories/current")
async def get_current_categories(db: Session = Depends(get_db)):
    """
    Get the currently active category version with all limits.

    Returns the most recent version (by valid_from date) where valid_to is NULL.
    Includes all category limits (A-K) for that version.
    """
    # Find the current version (valid_to is NULL, most recent valid_from)
    current_version = (
        db.query(MonotributoCategoryVersion)
        .filter(MonotributoCategoryVersion.valid_to == None)
        .order_by(MonotributoCategoryVersion.valid_from.desc())
        .first()
    )

    if not current_version:
        raise HTTPException(
            status_code=404,
            detail="No hay una tabla de categorías vigente."
        )

    # Get all limits for this version
    limits = (
        db.query(MonotributoCategoryLimit)
        .filter(MonotributoCategoryLimit.version_id == current_version.id)
        .order_by(MonotributoCategoryLimit.category_letter)
        .all()
    )

    # Build response
    return {
        "version": {
            "id": current_version.id,
            "name": current_version.name,
            "valid_from": current_version.valid_from,
            "valid_to": current_version.valid_to,
            "notes": current_version.notes,
        },
        "categories": [
            {
                "category_letter": limit.category_letter,
                "annual_income_limit_services": float(limit.annual_income_limit_services),
                "annual_income_limit_goods": float(limit.annual_income_limit_goods),
                "surface_limit_m2": limit.surface_limit_m2,
                "electricity_limit_kwh": limit.electricity_limit_kwh,
                "annual_rent_limit_ars": float(limit.annual_rent_limit_ars) if limit.annual_rent_limit_ars else None,
                "integrated_tax_services": float(limit.integrated_tax_services) if limit.integrated_tax_services else None,
                "integrated_tax_goods": float(limit.integrated_tax_goods) if limit.integrated_tax_goods else None,
                "pension_contribution_services": float(limit.pension_contribution_services) if limit.pension_contribution_services else None,
                "pension_contribution_goods": float(limit.pension_contribution_goods) if limit.pension_contribution_goods else None,
                "social_security_services": float(limit.social_security_services) if limit.social_security_services else None,
                "social_security_goods": float(limit.social_security_goods) if limit.social_security_goods else None,
                "total_monthly_services": float(limit.total_monthly_services) if limit.total_monthly_services else None,
                "total_monthly_goods": float(limit.total_monthly_goods) if limit.total_monthly_goods else None,
            }
            for limit in limits
        ]
    }


def _add_version(db: Session, name: str, version_info: dict, categories: List[dict]) -> MonotributoCategoryVersion:
    now = datetime.now(timezone.utc)
    version = MonotributoCategoryVersion(
        id=str(uuid.uuid4()),
        name=name,
        valid_from=version_info["valid_from"],
        valid_to=None,
        notes=version_info["notes"],
        created_at=now,
    )
    db.add(version)
    for cat_data in categories:
        db.add(MonotributoCategoryLimit(id=str(uuid.uuid4()), version_id=version.id, **cat_data, created_at=now))
    return version


def _next_version_name(db: Session, current: MonotributoCategoryVersion) -> str:
    # "2025-v1" -> "2025-v2"
    parts = current.name.split("-v")
    if len(parts) == 2 and parts[1].isdigit():
        return f"{parts[0]}-v{int(parts[1]) + 1}"
    return f"2025-v{db.query(MonotributoCategoryVersion).count() + 1}"


@router.post("/categories/update")
async def update_categories_from_arca(db: Session = Depends(get_db)):
    """
    Update Monotributo categories from ARCA website.

    - Scrapes current data from ARCA
    - Creates a new version only when the limits changed; the previous one
      ends where the new one starts (ARCA's "Valores de aplicación desde")
    - Category versions are immutable otherwise
    """
    scraper = ARCAScraper()
    try:
        scraped_data = scraper.scrape()
    except Exception:
        # Upstream failure: log the details, return a generic message
        logger.exception("ARCA scrape failed")
        raise HTTPException(
            status_code=502,
            detail="No se pudo consultar la tabla de ARCA. Probá más tarde."
        )
    version_info, categories = scraped_data["version_info"], scraped_data["categories"]
    letters = sorted(c["category_letter"] for c in categories)
    if letters != list(CATEGORY_LETTERS):
        # A partial table would break every check against category K: save nothing
        logger.error("ARCA table incomplete: categories %s", letters)
        raise HTTPException(
            status_code=502,
            detail="La tabla de ARCA llegó incompleta (necesita las categorías de la A a la K). No se guardó nada."
        )

    current_version = (
        db.query(MonotributoCategoryVersion)
        .filter(MonotributoCategoryVersion.valid_to == None)
        .order_by(MonotributoCategoryVersion.valid_from.desc())
        .first()
    )

    if not current_version:
        new_version = _add_version(db, "2025-v1", version_info, categories)
        db.commit()
        return {
            "status": "created",
            "message": "First version created from ARCA data",
            "version_name": new_version.name,
            "categories_count": len(categories)
        }

    current_limits = (
        db.query(MonotributoCategoryLimit)
        .filter(MonotributoCategoryLimit.version_id == current_version.id)
        .order_by(MonotributoCategoryLimit.category_letter)
        .all()
    )

    # Only the limits decide: a different start date alone is not a new table
    if not _has_data_changed(current_limits, categories):
        return {
            "status": "up_to_date",
            "message": "Categories are already up to date with ARCA",
            "version_name": current_version.name,
            "valid_from": current_version.valid_from
        }

    if version_info["valid_from"] <= current_version.valid_from:
        # Saving it would make "the table in force on a date" ambiguous
        raise HTTPException(
            status_code=409,
            detail=(
                f"La nueva tabla de ARCA empieza el {version_info['valid_from']}, no después de la actual "
                f"({current_version.valid_from}). No se guardó nada."
            ),
        )

    current_version.valid_to = version_info["valid_from"]
    new_version = _add_version(db, _next_version_name(db, current_version), version_info, categories)
    db.commit()

    return {
        "status": "updated",
        "message": "New version created from ARCA data",
        "old_version": current_version.name,
        "new_version": new_version.name,
        "valid_from": new_version.valid_from,
        "categories_count": len(categories),
        "changes_detected": True
    }


def _has_data_changed(current_limits: List[MonotributoCategoryLimit], scraped_categories: List[dict]) -> bool:
    """
    Compare current database limits with scraped ARCA data.
    Returns True if any significant differences are found.
    """
    if len(current_limits) != len(scraped_categories):
        return True

    # Create lookup dict for scraped data
    scraped_dict = {cat['category_letter']: cat for cat in scraped_categories}

    for limit in current_limits:
        scraped = scraped_dict.get(limit.category_letter)
        if not scraped:
            return True  # Category missing in scraped data

        # Compare key financial fields
        if (
            limit.annual_income_limit_services != scraped['annual_income_limit_services'] or
            limit.annual_income_limit_goods != scraped['annual_income_limit_goods'] or
            limit.total_monthly_services != scraped['total_monthly_services'] or
            limit.total_monthly_goods != scraped['total_monthly_goods']
        ):
            return True

    return False


@router.get("/usage")
async def get_category_usage(db: Session = Depends(get_db)):
    """
    Monotributo status as ARCA computes it (services/monotributo_status.py):
    the rolling exclusion window against category K, the recategorization
    window in progress and the last closed one, with pending (unlocked)
    invoices reported apart from the audited totals. Money is sent as exact
    decimal strings.
    """
    if not db.query(UserSettings).first():
        now = datetime.now(timezone.utc)
        db.add(UserSettings(
            id=str(uuid.uuid4()), company_name=None, current_category=None, income_type="services",
            created_at=now, updated_at=now,
        ))
        db.commit()

    today = argentina_today()
    status = load_status(db, today)
    if status.table is None:
        first = db.query(MonotributoCategoryVersion).order_by(MonotributoCategoryVersion.valid_from).first()
        if first is not None:
            # ARCA publishes its tables ahead of time; none of the stored ones is in force yet
            raise HTTPException(
                status_code=404,
                detail=f"La tabla de ARCA guardada empieza el {first.valid_from}: ninguna está vigente el {today}."
            )
        raise HTTPException(
            status_code=404,
            detail="No hay una tabla de categorías vigente. Cargala desde ARCA en Categorías."
        )
    return status_to_json(status)
