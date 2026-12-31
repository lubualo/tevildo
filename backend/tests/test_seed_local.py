"""
scripts/seed_local.py (`make seed`): fills what is empty in a local database,
takes your own values from an untracked file, and refuses any other database.
"""
import json
import uuid
from datetime import datetime

import pytest
from sqlalchemy import select

from app.models import Invoice, InvoiceTemplate, MonotributoCategoryVersion, UserSettings
from app.settings import settings
from scripts import seed_local
from scripts.seed_local import SeedError, read_local_file, seed


@pytest.fixture
def categories(db_session):
    """Stands in for ARCA's page: the seed must not need the network in tests."""
    calls = []

    def load() -> None:
        calls.append(1)
        db_session.add(MonotributoCategoryVersion(
            id=str(uuid.uuid4()), name="2025-v1", valid_from="2026-08-01", created_at=datetime(2026, 8, 1),
        ))
        db_session.commit()

    load.calls = calls
    return load


def test_an_empty_database_gets_ajustes_templates_and_categories(db_session, categories):
    report = seed(db_session, {}, categories)

    ajustes = db_session.scalars(select(UserSettings)).one()
    assert (ajustes.company_name, ajustes.activity_start_date) == ("Ana Pérez (datos de prueba)", "2026-01-01")
    assert ajustes.issuer_address and ajustes.gross_income_id  # issuing needs them all
    templates = {t.invoice_type: t for t in db_session.scalars(select(InvoiceTemplate))}
    assert (templates["E"].point_of_sale, templates["E"].currency, templates["E"].client_country) == (4, "USD", 212)
    assert (templates["C"].point_of_sale, templates["C"].currency, templates["C"].doc_type) == (3, "ARS", 99)
    assert db_session.scalars(select(MonotributoCategoryVersion)).one().name == "2025-v1"
    assert db_session.scalars(select(Invoice)).all() == []  # never an invoice
    assert report["Categorías"] == "loaded from ARCA's page" and "created 2" in report["Plantillas"]


def test_seeding_twice_changes_nothing(db_session, categories):
    seed(db_session, {}, categories)
    report = seed(db_session, {"settings": {"company_name": "Otra"}}, categories)
    assert set(report.values()) == {"kept (already there)"}
    assert db_session.scalars(select(UserSettings)).one().company_name == "Ana Pérez (datos de prueba)"
    assert len(db_session.scalars(select(InvoiceTemplate)).all()) == 2 and len(categories.calls) == 1


def test_the_blank_row_the_app_makes_on_first_visit_is_filled(db_session, categories):
    """Opening the app before `make seed` leaves an empty Ajustes row: that is not "already there"."""
    db_session.add(UserSettings(id="first-visit", company_name=None, current_category=None, income_type="services"))
    db_session.commit()

    report = seed(db_session, {"settings": {"company_name": "Juana Real"}}, categories)
    ajustes = db_session.scalars(select(UserSettings)).one()  # the same row, not a second one
    assert (ajustes.id, ajustes.company_name) == ("first-visit", "Juana Real")
    assert ajustes.issuer_address == seed_local.SETTINGS["issuer_address"]
    assert report["Ajustes"] == "created for 'Juana Real'"


def test_ajustes_with_anything_typed_are_kept(db_session, categories):
    db_session.add(UserSettings(id="mine", company_name=None, current_category="C", income_type="services"))
    db_session.commit()

    report = seed(db_session, {}, categories)
    ajustes = db_session.scalars(select(UserSettings)).one()
    assert (ajustes.company_name, ajustes.current_category, ajustes.issuer_address) == (None, "C", None)
    assert report["Ajustes"] == "kept (already there)"


def test_your_own_values_replace_the_made_up_ones(db_session, categories):
    own_template = seed_local.TEMPLATES[0] | {"name": "Cliente real", "amount": "2500.00"}
    seed(db_session, {"settings": {"company_name": "Juana Real", "current_category": "D"},
                      "templates": [own_template]}, categories)
    ajustes = db_session.scalars(select(UserSettings)).one()
    assert (ajustes.company_name, ajustes.current_category) == ("Juana Real", "D")
    assert ajustes.issuer_address == seed_local.SETTINGS["issuer_address"]  # what you leave out stays made up
    assert [t.name for t in db_session.scalars(select(InvoiceTemplate))] == ["Cliente real"]


def test_categories_that_did_not_load_do_not_stop_the_rest(db_session):
    report = seed(db_session, {}, lambda: None)
    assert "NOT loaded" in report["Categorías"]
    assert db_session.scalars(select(UserSettings)).one() and len(db_session.scalars(select(InvoiceTemplate)).all()) == 2


@pytest.mark.parametrize("local", [
    {"settings": {"current_category": "Z"}},
    {"settings": {"activity_start_date": "not a date"}},
    {"templates": [seed_local.TEMPLATES[0] | {"client_country": None}]},  # a Factura E needs its country
    {"templates": [seed_local.TEMPLATES[1] | {"nombre": "typo"}]},
])
def test_a_wrong_value_stops_the_seed_and_writes_nothing(db_session, categories, local):
    with pytest.raises(SeedError, match="not valid"):
        seed(db_session, local, categories)
    assert db_session.scalars(select(UserSettings)).all() == []
    assert db_session.scalars(select(InvoiceTemplate)).all() == [] and categories.calls == []


def test_the_local_file_is_optional_and_checked(tmp_path):
    path = tmp_path / "seed.local.json"
    assert read_local_file(path) == {}
    path.write_text(json.dumps({"settings": {"company_name": "Juana Real"}}), encoding="utf-8")
    assert read_local_file(path) == {"settings": {"company_name": "Juana Real"}}
    path.write_text(json.dumps({"setings": {}}), encoding="utf-8")
    with pytest.raises(SeedError, match="unknown keys"):
        read_local_file(path)
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(SeedError, match="not valid JSON"):
        read_local_file(path)


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://user:pw@ep-example.sa-east-1.aws.neon.tech/neondb",  # a deployment
    "postgresql+psycopg://tevildo:tevildo@postgres:5432/tevildo_test",  # not the dev database
])
def test_only_the_local_database_is_seeded(db_session, monkeypatch, capsys, url):
    monkeypatch.setattr(settings, "database_url", url)
    assert seed_local.main() == 1
    assert "Refusing to run" in capsys.readouterr().err
    assert db_session.scalars(select(UserSettings)).all() == []
