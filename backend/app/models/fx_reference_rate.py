"""
Reference exchange rate (dólar MEP), shown next to ARS amounts as US$.

Display only: these rows never feed invoices, FX snapshots, Monotributo
windows or exports. Each invoice keeps its own fx_rate. Rows are append-only:
a new quote is a new row, so any US$ figure shown can be traced to the quote
behind it.
"""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Numeric, String, UniqueConstraint

from app.database import Base


class FxReferenceRate(Base):
    __tablename__ = "fx_reference_rate"

    id = Column(String, primary_key=True)  # UUID as TEXT

    kind = Column(String, nullable=False)  # "MEP"
    source = Column(String, nullable=False)  # "dolarapi" | "argentinadatos"
    # When the provider quoted it (naive UTC)
    quoted_at = Column(DateTime, nullable=False)
    # ARS per USD
    buy = Column(Numeric(precision=14, scale=4), nullable=False)
    sell = Column(Numeric(precision=14, scale=4), nullable=False)

    # When Tevildo fetched it (naive UTC)
    fetched_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("source", "kind", "quoted_at", name="uq_fx_reference_quote"),
    )

    def __repr__(self) -> str:
        return f"<FxReferenceRate({self.kind} {self.sell} at {self.quoted_at} from {self.source})>"
