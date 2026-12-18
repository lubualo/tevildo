"""
Every call made to ARCA's web services, with its answer or its failure.

Append-only audit trail: one row per call, timeouts included; rows are never
updated or deleted. Bodies are stored after redaction
(services/arca/request_log.py): no access tokens, signatures or signed login
requests.
"""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Index, Integer, String, Text

from app.database import Base


class ArcaRequestLog(Base):
    __tablename__ = "arca_request_log"

    id = Column(String, primary_key=True)  # UUID as TEXT

    environment = Column(String, nullable=False)  # "homologacion" | "produccion"
    service = Column(String, nullable=False)  # "wsaa" | "wsfe" | "wsfex"
    operation = Column(String, nullable=False)  # e.g. "FEDummy"
    url = Column(String, nullable=False)

    # When the call started (naive UTC) and how long it took
    requested_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    duration_ms = Column(Integer, nullable=False)

    # How the call itself ended (services/arca/transport.py, Outcome)
    outcome = Column(String, nullable=False)
    http_status = Column(Integer, nullable=True)  # NULL when there was no answer
    request_body = Column(Text, nullable=True)  # redacted; NULL for a GET
    response_body = Column(Text, nullable=True)  # redacted; NULL when there was no answer

    __table_args__ = (
        Index("ix_arca_request_log_requested_at", "requested_at"),
    )

    def __repr__(self) -> str:
        return f"<ArcaRequestLog({self.environment} {self.service}.{self.operation}: {self.outcome})>"
