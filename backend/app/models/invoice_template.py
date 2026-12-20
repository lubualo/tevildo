"""
Invoice templates: what a recurring invoice to the same client looks like.

A template is configuration, not a record: it can be edited at any time, and
each issued invoice keeps its own copy of what was sent to ARCA (Phase 8), so
editing a template never changes the past. Templates are archived instead of
deleted, because issued invoices refer to the one they came from.

There is no exchange rate here: it changes daily, so it is chosen when issuing.
"""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Column, DateTime, Index, Integer, Numeric, String, Text, text

from app.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class InvoiceTemplate(Base):
    __tablename__ = "invoice_template"

    id = Column(String, primary_key=True)  # UUID as TEXT
    name = Column(String, nullable=False)

    # "E" (export, WSFEXv1) | "C" (domestic, WSFEv1)
    invoice_type = Column(String, nullable=False)
    point_of_sale = Column(Integer, nullable=False)

    # Client
    client_name = Column(String, nullable=False)
    client_address = Column(String, nullable=True)
    # Factura E: ARCA's destination country code (Dst_cmp), the client's tax
    # ID abroad (Id_impositivo) and the invoice language (Idioma_cbte)
    client_country = Column(Integer, nullable=True)
    client_tax_id = Column(String, nullable=True)
    language = Column(Integer, nullable=True)
    # Factura C: ARCA's document type (DocTipo) and number, and the client's
    # IVA condition (CondicionIVAReceptorId)
    doc_type = Column(Integer, nullable=True)
    doc_number = Column(String, nullable=True)
    iva_condition = Column(Integer, nullable=True)

    # What is billed
    currency = Column(String, nullable=False)  # E: USD, C: ARS
    description = Column(Text, nullable=False)
    amount = Column(Numeric(precision=12, scale=2), nullable=True)  # optional default, in `currency`
    payment_days = Column(Integer, nullable=False)  # due date = issue date + days
    service_period = Column(String, nullable=False)  # "previous_month" | "current_month"

    # Naive UTC
    created_at = Column(DateTime, nullable=False, default=_now)
    updated_at = Column(DateTime, nullable=False, default=_now, onupdate=_now)
    archived_at = Column(DateTime, nullable=True)

    __table_args__ = (
        CheckConstraint("invoice_type IN ('E', 'C')", name="valid_template_invoice_type"),
        CheckConstraint(
            "(invoice_type = 'E' AND currency = 'USD') OR (invoice_type = 'C' AND currency = 'ARS')",
            name="valid_template_currency",
        ),
        CheckConstraint("point_of_sale BETWEEN 1 AND 99998", name="valid_template_point_of_sale"),
        CheckConstraint("amount IS NULL OR amount > 0", name="valid_template_amount"),
        CheckConstraint("payment_days BETWEEN 0 AND 365", name="valid_template_payment_days"),
        CheckConstraint(
            "service_period IN ('previous_month', 'current_month')", name="valid_template_service_period"
        ),
        # Names identify templates in the issue flow; archived ones free theirs
        Index(
            "uq_invoice_template_active_name", "name",
            unique=True, postgresql_where=text("archived_at IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<InvoiceTemplate({self.name!r} {self.invoice_type} pv {self.point_of_sale})>"
