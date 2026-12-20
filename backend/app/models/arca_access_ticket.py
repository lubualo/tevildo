"""
The access ticket ARCA's login (WSAA) gave for each service.

A cache, not a record: one row per environment and service, replaced when a
new ticket is obtained (the logins themselves are in arca_request_log). It
holds live credentials for up to 12 hours, so it is left out of data copies.
"""
from sqlalchemy import Column, DateTime, String, Text, UniqueConstraint

from app.database import Base


class ArcaAccessTicket(Base):
    __tablename__ = "arca_access_ticket"

    id = Column(String, primary_key=True)  # UUID as TEXT

    environment = Column(String, nullable=False)  # "homologacion" | "produccion"
    service = Column(String, nullable=False)  # "wsfe" | "wsfex"
    # Which certificate it was obtained with: another one needs its own ticket
    certificate_sha256 = Column(String, nullable=False)

    token = Column(Text, nullable=False)
    sign = Column(Text, nullable=False)
    # As WSAA dated it (naive UTC)
    generated_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)

    __table_args__ = (
        UniqueConstraint("environment", "service", name="uq_arca_access_ticket_service"),
    )

    def __repr__(self) -> str:
        return f"<ArcaAccessTicket({self.environment} {self.service} until {self.expires_at})>"
