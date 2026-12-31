"""
Invoice business rules.

Locking is permanent (no edit, no delete), so an invoice may only be locked
once every value that reports and Monotributo totals depend on is present.
An invoice without an issue date, for example, would be silently left out of
the rolling 12-month total forever.

A credit note (nota de crédito) is locked under the same rule plus its own:
it must point at the invoice it cancels, and cancel it in full. Tevildo keeps
no partial credit notes (user, 2026-12-31), and locking one as if it were a
full cancellation would take the whole invoice out of the totals.
"""
from decimal import Decimal
from typing import Protocol

from app.models.invoice import CREDIT_NOTE

LOCAL_CURRENCY = "ARS"
CENTS = Decimal("0.01")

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
    "cancels_invoice_id": "factura que anula",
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
    document_kind: str
    cancels_invoice_id: str | None


class CancelledInvoice(Protocol):
    """What a credit note's rules read from the invoice it cancels."""

    document_kind: str
    invoice_type: str | None
    invoice_number: str | None
    issue_date: str | None
    currency: str | None
    total_original: Decimal | float | None
    total_ars: Decimal | float | None
    locked_at: object | None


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
    A credit note also needs the invoice it cancels.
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
    if invoice.document_kind == CREDIT_NOTE and _blank(invoice.cancels_invoice_id):
        missing.add("cancels_invoice_id")
    return [name for name in LOCK_FIELD_LABELS if name in missing]


def describe_missing(fields: list[str]) -> str:
    """Human-readable list, e.g. "fecha de emisión, total en pesos"."""
    return ", ".join(LOCK_FIELD_LABELS[name] for name in fields)


def _cents(value: Decimal | float | None) -> Decimal | None:
    return None if value is None else Decimal(str(value)).quantize(CENTS)


def _cancelled_amount(document: LockableInvoice | CancelledInvoice) -> Decimal | None:
    """The amount a full cancellation must match: in the document's own currency."""
    foreign = not _blank(document.currency) and document.currency != LOCAL_CURRENCY
    return _cents(document.total_original if foreign else document.total_ars)


def _missing_to_compare(target: CancelledInvoice) -> list[str]:
    """What a credit note is compared with and `target` lacks: only an invoice locked before the lock rule."""
    missing = {name for name in ("issue_date", "invoice_type", "currency") if _blank(getattr(target, name))}
    foreign = not _blank(target.currency) and target.currency != LOCAL_CURRENCY
    if _cancelled_amount(target) is None:
        missing.add("total_original" if foreign else "total_ars")
    return [name for name in LOCK_FIELD_LABELS if name in missing]


def link_problem(target: CancelledInvoice, already_cancelled: bool) -> str | None:
    """Why a credit note can't point at `target` (None when it can). User-facing, Spanish."""
    if target.document_kind == CREDIT_NOTE:
        return "Una nota de crédito anula una factura, no otra nota de crédito."
    if already_cancelled:
        return "Esa factura ya tiene una nota de crédito."
    return None


def credit_note_lock_problem(credit_note: LockableInvoice, target: CancelledInvoice) -> str | None:
    """
    Why a complete credit note can't be locked against `target` (None when it can).

    Checked when locking, not when linking: until then both documents can
    still be corrected.
    """
    number = target.invoice_number or "sin número"
    if target.locked_at is None:
        return f"Bloqueá primero la factura {number}: una nota de crédito solo anula una factura bloqueada."
    unknown = _missing_to_compare(target)
    if unknown:
        return (
            f"La factura {number} está bloqueada sin {describe_missing(unknown)}: Tevildo no puede comprobar "
            f"que esta nota de crédito la anula."
        )
    if credit_note.invoice_type != target.invoice_type:
        return (
            f"La nota de crédito es tipo {credit_note.invoice_type} y la factura {number} es tipo "
            f"{target.invoice_type}: tienen que ser del mismo tipo."
        )
    if credit_note.currency != target.currency:
        return f"La nota de crédito y la factura {number} tienen que estar en la misma moneda."
    if _cancelled_amount(credit_note) != _cancelled_amount(target):
        return (
            f"Tevildo solo registra anulaciones totales: el importe de la nota de crédito no coincide con el de "
            f"la factura {number}."
        )
    if credit_note.issue_date < target.issue_date:  # ISO dates: string order is date order
        return f"La nota de crédito no puede tener fecha anterior a la de la factura {number}."
    return None
