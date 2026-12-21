"""
One attempt to have ARCA authorize an invoice (services/arca/issuance.py).

The row is written and committed ("about to issue number N") before the
request is sent, so a crash or a lost answer never leaves an invoice ARCA may
have authorized without a trace. Rows are never deleted and only move forward:

    pending -> authorized | rejected | unknown
    unknown (or a pending that was sent) -> authorized | not_issued | conflict
    conflict -> authorized | not_issued (the latter only with a note)

An unresolved row (pending, unknown, conflict) blocks its sequence
(environment, type, punto de venta): the partial unique index below is the lock.
"""
from datetime import datetime, timezone

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, Text, text

from app.database import Base

UNRESOLVED_STATES = ("pending", "unknown", "conflict")
STATES = ("pending", "authorized", "rejected", "unknown", "not_issued", "conflict")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class ArcaIssuance(Base):
    __tablename__ = "arca_issuance"

    id = Column(String, primary_key=True)  # UUID as TEXT

    # The sequence and the number asked for
    environment = Column(String, nullable=False)  # "homologacion" | "produccion"
    invoice_type = Column(String, nullable=False)  # "E" | "C"
    point_of_sale = Column(Integer, nullable=False)
    number = Column(BigInteger, nullable=False)
    # Factura E only: WSFEXv1's request Id (FEXGetLast_ID + 1). Never reused.
    request_id = Column(BigInteger, nullable=True)
    template_id = Column(String, ForeignKey("invoice_template.id"), nullable=True)

    # JSON: {"arca": exact fields sent (no Token/Sign), "printed": what the PDF
    # shows besides them (issuer, client, period)}. Enough to rebuild the PDF.
    request_json = Column(Text, nullable=False)
    state = Column(String, nullable=False)

    # ARCA's answer (authorized): the CAE and its due date (ISO-8601 YYYY-MM-DD)
    cae = Column(String, nullable=True)
    cae_due_date = Column(String, nullable=True)
    # JSON: ARCA's answer, its observations, and what resolving it found
    arca_result_json = Column(Text, nullable=True)
    # Why it wasn't authorized: ARCA's code and words, or what went wrong
    error_code = Column(String, nullable=True)
    error_message = Column(Text, nullable=True)
    # Why a conflict was dismissed (written by the user)
    resolution_note = Column(Text, nullable=True)

    # The locked invoice made from it; NULL while authorized without a PDF yet
    invoice_id = Column(String, ForeignKey("invoice.id"), nullable=True, unique=True)

    # Naive UTC. sent_at is committed right before the request leaves: NULL
    # means it was never sent.
    created_at = Column(DateTime, nullable=False, default=_now)
    sent_at = Column(DateTime, nullable=True)
    resolved_at = Column(DateTime, nullable=True)

    __table_args__ = (
        CheckConstraint(f"state IN ({_in(STATES)})", name="valid_issuance_state"),
        CheckConstraint("invoice_type IN ('E', 'C')", name="valid_issuance_invoice_type"),
        CheckConstraint("environment IN ('homologacion', 'produccion')", name="valid_issuance_environment"),
        CheckConstraint("(invoice_type = 'E') = (request_id IS NOT NULL)", name="valid_issuance_request_id"),
        CheckConstraint("number > 0", name="valid_issuance_number"),
        CheckConstraint("state = 'authorized' OR invoice_id IS NULL", name="valid_issuance_invoice"),
        # The lock: one unresolved issuance per sequence
        Index(
            "uq_arca_issuance_unresolved", "environment", "invoice_type", "point_of_sale",
            unique=True, postgresql_where=text(f"state IN ({_in(UNRESOLVED_STATES)})"),
        ),
        Index(
            "uq_arca_issuance_authorized_number", "environment", "invoice_type", "point_of_sale", "number",
            unique=True, postgresql_where=text("state = 'authorized'"),
        ),
        Index(
            "uq_arca_issuance_request_id", "environment", "request_id",
            unique=True, postgresql_where=text("request_id IS NOT NULL"),
        ),
    )

    def __repr__(self) -> str:
        return f"<ArcaIssuance({self.invoice_type} {self.point_of_sale}-{self.number} {self.state})>"
