"""
Fill an empty local database with what has to be there before anything can be
tried: Ajustes, the Monotributo category table and two test templates (one
Factura E, one Factura C, on the test points of sale).

Usage: make seed   (docker compose exec backend python -m scripts.seed_local)

Each part is written only when its table is empty, so running it twice changes
nothing, and it never writes an invoice. The category table is read from
ARCA's public page (the only step that needs the network); if that fails, the
rest is still seeded and the Monotributo page's button loads it later.

The values in this file are made up. Real ones (your name, your address, your
own templates) go in backend/data/seed.local.json, which git ignores:

    {
      "settings": {"company_name": "...", "issuer_address": "...", "gross_income_id": "...",
                   "activity_start_date": "2026-01-01", "current_category": "A", "income_type": "services"},
      "templates": [{"name": "...", "invoice_type": "E", "point_of_sale": 4, "...": "..."}]
    }

Either key may be left out. Both are checked with the same rules as the
screens (Ajustes and Plantillas), so a wrong value stops the seed.

Safety: local only. It refuses any database but the compose one.
"""
import json
import sys
import uuid
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.api.settings import SettingsUpdate
from app.api.templates import TemplateInput
from app.models import InvoiceTemplate, MonotributoCategoryVersion, UserSettings
from app.services.templates import TemplateValues, check_template

LOCAL_HOSTS = frozenset({"postgres", "localhost", "127.0.0.1"})
LOCAL_DATABASE = "tevildo"
LOCAL_FILE_NAME = "seed.local.json"

# Made up: nobody's real data
SETTINGS = {
    "company_name": "Ana Pérez (datos de prueba)",
    "current_category": "A",
    "income_type": "services",
    "activity_start_date": "2026-01-01",
    "issuer_address": "Av. Siempreviva 742, CABA",
    "gross_income_id": "Exento",
}
TEMPLATES = [
    {
        "name": "Prueba E (Acme)", "invoice_type": "E", "point_of_sale": 4, "client_name": "Acme Inc.",
        "client_address": "1 Main St, Springfield, IL 62701", "client_country": 212,  # ARCA's code: Estados Unidos
        "client_tax_id": "12-3456789", "language": 2,  # English
        "description": "Software development services (test)", "amount": "100.00", "payment_days": 10,
        "service_period": "previous_month",
    },
    {
        "name": "Prueba C (consumidor final)", "invoice_type": "C", "point_of_sale": 3,
        "client_name": "Consumidor Final", "doc_type": 99, "iva_condition": 5,  # ARCA's codes: consumidor final
        "description": "Servicio de prueba", "amount": "1000.00", "payment_days": 10,
        "service_period": "previous_month",
    },
]


class SeedError(Exception):
    """The seed can't go on. The message is for the person running it."""


def read_local_file(path: Path) -> dict:
    """Your own values, if the file is there. Unknown keys are refused: a typo would be ignored silently."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise SeedError(f"{path.name} is not valid JSON: {error}") from None
    unknown = set(data) - {"settings", "templates"} if isinstance(data, dict) else {"(not an object)"}
    if unknown:
        raise SeedError(f"{path.name}: unknown keys {sorted(unknown)}; use \"settings\" and \"templates\".")
    return data


def _is_empty(db: Session, model: type) -> bool:
    return db.scalar(select(func.count()).select_from(model)) == 0


# What a person types in Ajustes (income_type has a default, so it tells nothing)
TYPED_SETTINGS = ("company_name", "current_category", "activity_start_date", "issuer_address", "gross_income_id")


def _never_filled(row: UserSettings) -> bool:
    """The blank row the app creates the first time it is opened: nobody typed anything into it."""
    return all(getattr(row, name) is None for name in TYPED_SETTINGS)


def _seed_settings(db: Session, values: dict) -> str:
    row = db.scalars(select(UserSettings)).first()
    if row is not None and not _never_filled(row):
        return "kept (already there)"
    checked = SettingsUpdate(**values).model_dump(exclude_none=True, mode="json")
    if row is None:
        row = UserSettings(id=str(uuid.uuid4()))
        db.add(row)
    for name, value in checked.items():
        setattr(row, name, value)
    return f"created for {row.company_name!r}"


def _seed_templates(db: Session, templates: list[dict]) -> str:
    if not _is_empty(db, InvoiceTemplate):
        return "kept (already there)"
    for values in templates:
        checked = check_template(TemplateValues(**TemplateInput(**values).model_dump()))
        db.add(InvoiceTemplate(id=str(uuid.uuid4()), currency=checked.currency, **vars(checked)))
    return f"created {len(templates)}: {', '.join(values['name'] for values in templates)}"


def _seed_categories(db: Session, load_categories: Callable[[], None]) -> str:
    if not _is_empty(db, MonotributoCategoryVersion):
        return "kept (already there)"
    load_categories()
    db.expire_all()
    if _is_empty(db, MonotributoCategoryVersion):
        return "NOT loaded (ARCA's page didn't answer): use the button on the Monotributo page"
    return "loaded from ARCA's page"


def seed(db: Session, local: dict, load_categories: Callable[[], None]) -> dict[str, str]:
    """Seed what is empty. Returns what happened to each part."""
    try:
        report = {
            "Ajustes": _seed_settings(db, SETTINGS | local.get("settings", {})),
            "Plantillas": _seed_templates(db, local.get("templates", TEMPLATES)),
        }
    except (ValueError, TypeError) as error:  # pydantic's and the template rules' errors
        db.rollback()
        raise SeedError(f"A seed value is not valid: {error}") from None
    db.commit()
    report["Categorías"] = _seed_categories(db, load_categories)
    return report


def main() -> int:
    from app.database import SessionLocal
    from app.settings import settings
    from scripts.seed_monotributo_from_arca import seed_from_arca

    url = make_url(settings.database_url)
    if url.host not in LOCAL_HOSTS or url.database != LOCAL_DATABASE:
        print(f"Refusing to run: {url.host}/{url.database} is not the local database.", file=sys.stderr)
        return 1
    local_file = Path(settings.tevildo_data_dir) / LOCAL_FILE_NAME
    try:
        with SessionLocal() as db:
            report = seed(db, read_local_file(local_file), seed_from_arca)
    except SeedError as error:
        print(f"Seed stopped: {error}", file=sys.stderr)
        return 1
    print(f"Own values: {local_file if local_file.exists() else 'none (made-up data)'}")
    for part, outcome in report.items():
        print(f"  {part}: {outcome}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
