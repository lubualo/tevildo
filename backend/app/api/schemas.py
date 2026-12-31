"""
Pydantic schemas for API request/response models.
"""
from datetime import date, datetime
from typing import Optional, List
from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from app.models.invoice import DOCUMENT_KINDS, INVOICE
from app.services.invoice_rules import missing_lock_fields

class InvoiceIssuance(BaseModel):
    """ARCA's authorization of an invoice Tevildo issued."""
    id: str
    cae: Optional[str] = None
    cae_due_date: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class LinkedDocument(BaseModel):
    """The other half of a cancellation: the invoice a credit note cancels, or the credit note of an invoice."""
    id: str
    invoice_type: Optional[str] = None
    invoice_number: Optional[str] = None
    issue_date: Optional[str] = None
    locked_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class InvoiceResponse(BaseModel):
    """Response model for a single invoice (or credit note: see document_kind)."""
    id: str
    status: str
    uploaded_at: datetime
    issue_date: Optional[str] = None
    invoice_type: Optional[str] = None
    point_of_sale: Optional[str] = None
    invoice_number: Optional[str] = None
    client_name: Optional[str] = None
    client_tax_id: Optional[str] = None
    currency: Optional[str] = None
    total_ars: Optional[float] = None
    total_original: Optional[float] = None
    fx_rate: Optional[float] = None
    fx_date: Optional[str] = None
    fx_source: Optional[str] = None
    notes: Optional[str] = None
    locked_at: Optional[datetime] = None
    # Issued by Tevildo through ARCA: the environment ("homologacion": a test
    # without fiscal value) and the authorization. Both null for uploads.
    arca_environment: Optional[str] = None
    issuance: Optional[InvoiceIssuance] = None
    # "invoice" or "credit_note". A credit note points at the invoice it
    # cancels (cancels); that invoice points back (cancelled_by). The invoice
    # counts as cancelled once its credit note is locked.
    document_kind: str = INVOICE
    cancels_invoice_id: Optional[str] = None
    cancels: Optional[LinkedDocument] = None
    cancelled_by: Optional[LinkedDocument] = None

    model_config = ConfigDict(from_attributes=True)  # Allows conversion from ORM models

    @computed_field  # type: ignore[prop-decorator]
    @property
    def missing_lock_fields(self) -> List[str]:
        """Fields still required before this invoice can be locked."""
        return missing_lock_fields(self)

class InvoiceListResponse(BaseModel):
    """Response model for invoice list endpoint."""
    invoices: List[InvoiceResponse]
    total: int
    skip: int
    limit: int

class FileInfo(BaseModel):
    """File information in upload response."""
    id: str
    path: str
    size: int
    sha256: str

class UploadResponse(BaseModel):
    """Response model for upload endpoint."""
    id: str
    status: str
    uploaded_at: datetime
    file: FileInfo

# Upper bounds mirror the DB column precision (Numeric(12,2) / Numeric(12,6)):
# without them Postgres raises "numeric field overflow" (a 500) instead of a 422.
MAX_AMOUNT = 9_999_999_999.99
MAX_FX_RATE = 999_999.999999
ISO_DATE = r"^\d{4}-\d{2}-\d{2}$"


class InvoiceUpdate(BaseModel):
    """Schema for updating invoice fields (all optional: partial update)."""
    model_config = ConfigDict(str_strip_whitespace=True)

    issue_date: Optional[str] = Field(None, pattern=ISO_DATE)
    invoice_type: Optional[str] = None
    invoice_number: Optional[str] = Field(None, max_length=32)
    client_name: Optional[str] = Field(None, max_length=255)
    client_tax_id: Optional[str] = Field(None, max_length=32)
    currency: Optional[str] = None
    total_ars: Optional[float] = Field(None, le=MAX_AMOUNT, allow_inf_nan=False)
    total_original: Optional[float] = Field(None, le=MAX_AMOUNT, allow_inf_nan=False)
    fx_rate: Optional[float] = Field(None, le=MAX_FX_RATE, allow_inf_nan=False)
    fx_date: Optional[str] = Field(None, pattern=ISO_DATE)
    fx_source: Optional[str] = Field(None, max_length=64)
    notes: Optional[str] = Field(None, max_length=5000)
    document_kind: Optional[str] = None
    # A credit note's invoice; null unlinks it. The rules are in services/invoice_rules.py
    cancels_invoice_id: Optional[str] = Field(None, min_length=1, max_length=64)

    @field_validator('document_kind')
    @classmethod
    def validate_document_kind(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in DOCUMENT_KINDS:
            raise ValueError(f"Document kind must be one of {list(DOCUMENT_KINDS)}, got: {v}")
        return v

    @field_validator('issue_date', 'fx_date')
    @classmethod
    def validate_date_format(cls, v: Optional[str]) -> Optional[str]:
        """Validate dates are real calendar dates in ISO format (YYYY-MM-DD)."""
        if v is None:
            return v
        try:
            date.fromisoformat(v)
            return v
        except ValueError:
            raise ValueError(f"Date must be in ISO format (YYYY-MM-DD), got: {v}")

    @field_validator('invoice_type')
    @classmethod
    def validate_invoice_type(cls, v: Optional[str]) -> Optional[str]:
        """Validate invoice type is one of the allowed values."""
        if v is None:
            return v
        allowed = ['A', 'B', 'C', 'E', 'M']
        if v not in allowed:
            raise ValueError(f"Invoice type must be one of {allowed}, got: {v}")
        return v

    @field_validator('currency')
    @classmethod
    def validate_currency(cls, v: Optional[str]) -> Optional[str]:
        """Validate currency is one of the allowed values."""
        if v is None:
            return v
        allowed = ['ARS', 'USD', 'EUR']
        if v not in allowed:
            raise ValueError(f"Currency must be one of {allowed}, got: {v}")
        return v

    @field_validator('total_ars', 'total_original', 'fx_rate')
    @classmethod
    def validate_positive_numbers(cls, v: Optional[float]) -> Optional[float]:
        """Validate numeric fields are positive."""
        if v is None:
            return v
        if v <= 0:
            raise ValueError(f"Value must be positive, got: {v}")
        return v
