"""
Invoice templates (services/templates.py): list, read, create, edit, archive.

Archived instead of deleted: issued invoices will refer to the template they
came from. An archived template can't be edited.
"""
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.invoice_template import InvoiceTemplate
from app.services.arca.codes import Code, arca_codes
from app.services.templates import InvoiceType, ServicePeriod, TemplateError, TemplateValues, check_template

router = APIRouter(prefix="/api/templates", tags=["templates"])

MAX_POINT_OF_SALE = 99998  # the highest punto de venta ARCA's services accept
MAX_PAYMENT_DAYS = 365
MAX_AMOUNT = Decimal("9999999999.99")  # NUMERIC(12, 2)

ShortText = Annotated[str, Field(min_length=1, max_length=200)]
OptionalText = Annotated[str | None, Field(max_length=300)]


class TemplateInput(BaseModel):
    """Every field, on create and on edit (a template is replaced whole)."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=80)]
    invoice_type: InvoiceType
    point_of_sale: Annotated[int, Field(ge=1, le=MAX_POINT_OF_SALE)]
    client_name: ShortText
    client_address: OptionalText = None
    client_country: int | None = None
    client_tax_id: Annotated[str | None, Field(max_length=50)] = None
    language: int | None = None
    doc_type: int | None = None
    doc_number: Annotated[str | None, Field(max_length=20)] = None
    iva_condition: int | None = None
    description: Annotated[str, Field(min_length=1, max_length=1000)]
    amount: Annotated[Decimal | None, Field(gt=0, le=MAX_AMOUNT, decimal_places=2)] = None
    payment_days: Annotated[int, Field(ge=0, le=MAX_PAYMENT_DAYS)]
    service_period: ServicePeriod

    @field_validator("client_address", "client_tax_id", "doc_number", mode="after")
    @classmethod
    def blank_is_none(cls, value: str | None) -> str | None:
        return value or None


class TemplateResponse(BaseModel):
    id: str
    name: str
    invoice_type: InvoiceType
    point_of_sale: int
    client_name: str
    client_address: str | None
    client_country: int | None
    client_tax_id: str | None
    language: int | None
    doc_type: int | None
    doc_number: str | None
    iva_condition: int | None
    currency: str
    description: str
    # Decimal string; money never travels as a float
    amount: str | None
    payment_days: int
    service_period: ServicePeriod
    # UTC, ISO-8601
    created_at: str
    updated_at: str
    archived_at: str | None


class CodeResponse(BaseModel):
    id: int
    name: str


class CodesResponse(BaseModel):
    countries: list[CodeResponse]
    languages: list[CodeResponse]
    doc_types: list[CodeResponse]
    iva_conditions: list[CodeResponse]


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() + "Z" if moment else None


def _response(template: InvoiceTemplate) -> TemplateResponse:
    return TemplateResponse(
        id=template.id,
        name=template.name,
        invoice_type=template.invoice_type,
        point_of_sale=template.point_of_sale,
        client_name=template.client_name,
        client_address=template.client_address,
        client_country=template.client_country,
        client_tax_id=template.client_tax_id,
        language=template.language,
        doc_type=template.doc_type,
        doc_number=template.doc_number,
        iva_condition=template.iva_condition,
        currency=template.currency,
        description=template.description,
        amount=f"{template.amount:.2f}" if template.amount is not None else None,
        payment_days=template.payment_days,
        service_period=template.service_period,
        created_at=_iso(template.created_at),
        updated_at=_iso(template.updated_at),
        archived_at=_iso(template.archived_at),
    )


def _checked(body: TemplateInput) -> TemplateValues:
    try:
        return check_template(TemplateValues(**body.model_dump()))
    except TemplateError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


def _require_unique_name(db: Session, name: str, except_id: str | None = None) -> None:
    query = select(InvoiceTemplate.id).where(InvoiceTemplate.name == name, InvoiceTemplate.archived_at.is_(None))
    if except_id:
        query = query.where(InvoiceTemplate.id != except_id)
    if db.execute(query).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ya hay una plantilla con ese nombre.")


def _apply(template: InvoiceTemplate, values: TemplateValues) -> None:
    for name, value in vars(values).items():
        setattr(template, name, value)
    template.currency = values.currency


def _code_list(codes: tuple[Code, ...]) -> list[CodeResponse]:
    return [CodeResponse(id=code.id, name=code.name) for code in codes]


def _get(db: Session, template_id: str) -> InvoiceTemplate:
    template = db.get(InvoiceTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No existe esa plantilla.")
    return template


@router.get("/codes", response_model=CodesResponse)
def get_codes() -> CodesResponse:
    """ARCA's countries, languages, document types and IVA conditions, for the template form."""
    codes = arca_codes()
    return CodesResponse(
        countries=_code_list(codes.countries),
        languages=_code_list(codes.languages),
        doc_types=_code_list(codes.doc_types),
        iva_conditions=_code_list(codes.iva_conditions),
    )


@router.get("", response_model=list[TemplateResponse])
def list_templates(include_archived: bool = False, db: Session = Depends(get_db)) -> list[TemplateResponse]:
    query = select(InvoiceTemplate).order_by(InvoiceTemplate.name)
    if not include_archived:
        query = query.where(InvoiceTemplate.archived_at.is_(None))
    return [_response(template) for template in db.execute(query).scalars()]


@router.get("/{template_id}", response_model=TemplateResponse)
def get_template(template_id: str, db: Session = Depends(get_db)) -> TemplateResponse:
    return _response(_get(db, template_id))


@router.post("", response_model=TemplateResponse, status_code=status.HTTP_201_CREATED)
def create_template(body: TemplateInput, db: Session = Depends(get_db)) -> TemplateResponse:
    values = _checked(body)
    _require_unique_name(db, values.name)
    template = InvoiceTemplate(id=str(uuid.uuid4()))
    _apply(template, values)
    db.add(template)
    db.commit()
    db.refresh(template)
    return _response(template)


@router.put("/{template_id}", response_model=TemplateResponse)
def update_template(template_id: str, body: TemplateInput, db: Session = Depends(get_db)) -> TemplateResponse:
    template = _get(db, template_id)
    if template.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="La plantilla está archivada.")
    values = _checked(body)
    _require_unique_name(db, values.name, except_id=template.id)
    _apply(template, values)
    db.commit()
    db.refresh(template)
    return _response(template)


@router.post("/{template_id}/archive", response_model=TemplateResponse)
def archive_template(template_id: str, db: Session = Depends(get_db)) -> TemplateResponse:
    """Hides it from the issue flow. Idempotent: archiving twice keeps the first date."""
    template = _get(db, template_id)
    if template.archived_at is None:
        template.archived_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.commit()
        db.refresh(template)
    return _response(template)
