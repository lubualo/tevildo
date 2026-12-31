"""Unit tests for the lock completeness rule (services/invoice_rules.py)."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.invoice_rules import describe_missing, missing_lock_fields


def _invoice(**overrides) -> SimpleNamespace:
    fields = {
        "issue_date": "2026-11-02",
        "invoice_type": "C",
        "invoice_number": "00001-00000001",
        "currency": "ARS",
        "total_original": None,
        "fx_rate": None,
        "total_ars": Decimal("150000.00"),
        "document_kind": "invoice",
        "cancels_invoice_id": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _usd_invoice(**overrides) -> SimpleNamespace:
    base = {
        "invoice_type": "E",
        "currency": "USD",
        "total_original": Decimal("1385.00"),
        "fx_rate": Decimal("1534.0000"),
        "total_ars": Decimal("2124590.00"),
    }
    base.update(overrides)
    return _invoice(**base)


def test_complete_ars_invoice_needs_no_fx():
    assert missing_lock_fields(_invoice()) == []


def test_complete_foreign_currency_invoice():
    assert missing_lock_fields(_usd_invoice()) == []


def test_empty_invoice_lists_every_base_field():
    empty = _invoice(issue_date=None, invoice_type=None, invoice_number=None, currency=None, total_ars=None)
    assert missing_lock_fields(empty) == ["issue_date", "invoice_type", "invoice_number", "currency", "total_ars"]


@pytest.mark.parametrize("field", ["issue_date", "invoice_type", "invoice_number", "currency"])
@pytest.mark.parametrize("blank", [None, "", "   "])
def test_each_text_field_is_required(field, blank):
    assert missing_lock_fields(_invoice(**{field: blank})) == [field]


@pytest.mark.parametrize("total", [None, Decimal("0"), Decimal("-1.00"), 0.0])
def test_ars_total_must_be_positive(total):
    assert missing_lock_fields(_invoice(total_ars=total)) == ["total_ars"]


@pytest.mark.parametrize("field", ["total_original", "fx_rate"])
@pytest.mark.parametrize("value", [None, Decimal("0")])
def test_foreign_currency_needs_fx_snapshot(field, value):
    assert missing_lock_fields(_usd_invoice(**{field: value})) == [field]


def test_floats_from_api_schema_are_accepted():
    assert missing_lock_fields(_usd_invoice(total_original=1385.0, fx_rate=1534.0, total_ars=2124590.0)) == []


def test_describe_missing_uses_labels_in_order():
    assert describe_missing(["issue_date", "total_ars"]) == "fecha de emisión, total en pesos"
