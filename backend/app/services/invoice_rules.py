"""
Invoice business rules.

Locking is permanent (no edit, no delete), so an invoice may only be locked
once every value that reports and Monotributo totals depend on is present.
An invoice without an issue date, for example, would be silently left out of
the rolling 12-month total forever.
"""
from decimal import Decimal
from typing import Protocol

LOCAL_CURRENCY = "ARS"

# Field name -> label used in user-facing messages (Spanish, like the UI).
# Order = display order.
LOCK_FIELD_LABELS: dict[str, str] = {
    "issue_date": "fecha de emisión",
    "invoice_type": "tipo",
    "invoice_number": "número",
    "currency": "moneda",
    "total_original": "total en moneda original",
    "fx_rate": "tipo de cambio",
    "total_ars": "total en pesos",
}


class LockableInvoice(Protocol):
    """The invoice fields the lock rule reads (ORM row or API schema)."""

    issue_date: str | None
    invoice_type: str | None
    invoice_number: str | None
    currency: str | None
    total_original: Decimal | float | None
    fx_rate: Decimal | float | None
    total_ars: Decimal | float | None


def _blank(value: str | None) -> bool:
    return value is None or not value.strip()


def _not_positive(value: Decimal | float | None) -> bool:
    return value is None or value <= 0


def missing_lock_fields(invoice: LockableInvoice) -> list[str]:
    """
    Names of the fields that must be filled before the invoice can be locked.

    Always required: issue date, type, number, currency and a positive ARS
    total. Foreign-currency invoices also need the original amount and the
    exchange rate (the FX snapshot; fx_date follows issue_date automatically).
    """
    missing: set[str] = {
        name
        for name in ("issue_date", "invoice_type", "invoice_number", "currency")
        if _blank(getattr(invoice, name))
    }
    if _not_positive(invoice.total_ars):
        missing.add("total_ars")
    if not _blank(invoice.currency) and invoice.currency != LOCAL_CURRENCY:
        if _not_positive(invoice.total_original):
            missing.add("total_original")
        if _not_positive(invoice.fx_rate):
            missing.add("fx_rate")
    return [name for name in LOCK_FIELD_LABELS if name in missing]


def describe_missing(fields: list[str]) -> str:
    """Human-readable list, e.g. "fecha de emisión, total en pesos"."""
    return ", ".join(LOCK_FIELD_LABELS[name] for name in fields)
