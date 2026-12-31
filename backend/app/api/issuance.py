"""
Issuing invoices through ARCA (services/arca/issuance.py): preview, issue,
list, resolve an unknown result, dismiss a conflict, complete a missing PDF,
read an authorized invoice back.

Homologación only for now. Every route that talks to ARCA is a plain `def`
(FastAPI runs it in a thread) and a POST: each call appends to arca_request_log.
"""
import json
import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.arca import get_arca_transport, problem_text, ready_credentials, require_enabled
from app.database import get_db
from app.models.arca_issuance import UNRESOLVED_STATES, ArcaIssuance
from app.services.arca import issuance as service
from app.services.arca.environment import ProductionRefused
from app.services.arca.errors import ArcaError
from app.services.arca.transport import ArcaTransport
from app.services.issue_check import IssueCheck
from app.services.storage import Storage, get_storage

router = APIRouter(prefix="/api/issuance", tags=["issuance"])
logger = logging.getLogger("tevildo")

MAX_AMOUNT = Decimal("9999999999.99")  # NUMERIC(12, 2)
MAX_NUMBER = 99_999_999  # ARCA's invoice numbers have 8 digits
MAX_RATE = Decimal("999999.999999")  # NUMERIC(12, 6)

_STATUS = {
    service.NotFound: status.HTTP_404_NOT_FOUND,
    service.IssueRefused: status.HTTP_422_UNPROCESSABLE_CONTENT,
    service.SequenceBlocked: status.HTTP_409_CONFLICT,
    service.PreviewOutdated: status.HTTP_409_CONFLICT,
    service.AcknowledgementRequired: status.HTTP_409_CONFLICT,
    service.NotResolvable: status.HTTP_409_CONFLICT,
}


class IssueBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: Annotated[str, Field(min_length=1, max_length=64)]
    issue_date: date
    amount: Annotated[Decimal, Field(gt=0, le=MAX_AMOUNT, decimal_places=2)]


class ConfirmBody(IssueBody):
    """The previewed values, plus what the user saw and agreed to."""
    expected_number: Annotated[int, Field(ge=1, le=MAX_NUMBER)]
    # Factura E: the rate shown in the preview (a decimal string); null for C
    expected_rate: Annotated[Decimal | None, Field(gt=0, le=MAX_RATE, decimal_places=6)] = None
    # Required when the preview said the invoice passes the K limit
    acknowledge_k: bool = False


class DismissBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    note: Annotated[str, Field(min_length=service.MIN_NOTE_LENGTH, max_length=2000)]


class LadderStep(BaseModel):
    letter: str
    limit: str


class LadderResponse(BaseModel):
    """The recategorization total on the category table, without and with the invoice."""

    steps: list[LadderStep]  # A to K, each with its annual limit
    total_before: str
    total_after: str
    annualized: bool


class CheckResponse(BaseModel):
    judged: bool
    # Decimal strings; money never travels as a float
    limit_k: str | None
    total_before: str
    total_after: str
    percent_before: str | None
    percent_after: str | None
    level_after: str | None
    exceeds_k: bool
    category_before: str | None
    category_after: str | None
    # Once this invoice is issued: ARS left before K (negative: over), and
    # before the projected category moves up
    left_to_k: str | None
    category_left: str | None
    ladder: LadderResponse | None


class PreviewResponse(BaseModel):
    template_id: str
    invoice_type: str
    point_of_sale: int
    number: int
    # e.g. "00004-00000001"
    number_text: str
    issue_date: str
    currency: str
    total: str
    rate: str
    rate_date: str | None
    total_ars: str
    service_from: str
    service_to: str
    payment_due: str
    client_name: str
    # How the invoice will identify the client (e.g. "CUIT" + its number, or "Tax ID")
    client_id_label: str
    client_id: str | None
    client_iva_condition: str | None
    client_country: str | None
    payment_method: str | None
    description: str
    # From Ajustes; null while missing (see missing_issuer_fields)
    issuer_name: str | None
    issuer_address: str | None
    is_test: bool
    check: CheckResponse
    missing_issuer_fields: list[str]
    # An unresolved issuance on this sequence: issuing waits until it is resolved
    blocked_by: str | None


class ConflictResponse(BaseModel):
    """A conflict's two sides, field by field (dates ISO, amounts as plain decimals)."""
    asked_at: str
    # ARCA's last authorized number on the sequence when it was asked
    last_number: int
    sent: dict[str, str]
    # Null: ARCA used the number but has no invoice under it
    found: dict[str, str] | None


class DifferenceResponse(BaseModel):
    field: str
    sent: str
    found: str


class VerificationResponse(BaseModel):
    """The last time ARCA answered about an authorized invoice, and whether it is what Tevildo sent."""
    outcome: Literal["verified", "mismatch", "failed"]
    checked_at: str
    # False with "mismatch": ARCA has no invoice under that number
    found: bool
    differences: list[DifferenceResponse]
    # A later attempt that ARCA didn't answer: the outcome above still stands
    retry_failed_at: str | None = None


class IssuanceResponse(BaseModel):
    id: str
    environment: str
    invoice_type: str
    point_of_sale: int
    number: int
    number_text: str
    request_id: int | None
    template_id: str | None
    state: str
    unresolved: bool
    # Authorized by ARCA, but the PDF and the invoice still need "Completar"
    pdf_missing: bool
    issue_date: str
    client_name: str
    currency: str
    total: str
    rate: str
    total_ars: str
    cae: str | None
    cae_due_date: str | None
    error_code: str | None
    error_message: str | None
    # ARCA's remarks on the invoice (e.g. the Monotributo limit codes)
    observations: list[dict]
    resolution_note: str | None
    invoice_id: str | None
    # UTC, ISO-8601
    created_at: str
    sent_at: str | None
    resolved_at: str | None
    # Unresolved only: from when "Consultar a ARCA" is accepted
    resolve_after: str | None
    conflict: ConflictResponse | None
    # Authorized only. Null: ARCA was never asked to show the invoice back
    verification: VerificationResponse | None


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() + "Z" if moment else None


def _check(check: IssueCheck) -> CheckResponse:
    def text(value: Decimal | None) -> str | None:
        return None if value is None else f"{value:f}"
    ladder = check.ladder and LadderResponse(
        steps=[LadderStep(letter=letter, limit=f"{limit:.2f}") for letter, limit in sorted(check.ladder.limits.items())],
        total_before=f"{check.ladder.total_before:.2f}",
        total_after=f"{check.ladder.total_after:.2f}",
        annualized=check.ladder.annualized,
    )
    return CheckResponse(
        judged=check.judged,
        limit_k=text(check.limit_k),
        total_before=f"{check.total_before:.2f}",
        total_after=f"{check.total_after:.2f}",
        percent_before=text(check.percent_before),
        percent_after=text(check.percent_after),
        level_after=check.level_after,
        exceeds_k=check.exceeds_k,
        category_before=check.category_before,
        category_after=check.category_after,
        left_to_k=text(check.left_to_k),
        category_left=text(check.category_left),
        ladder=ladder,
    )


def _conflict(row: ArcaIssuance) -> ConflictResponse | None:
    conflict = service.conflict_of(row)
    if conflict is None:
        return None
    return ConflictResponse(
        asked_at=conflict.asked_at + "Z", last_number=conflict.last_number, sent=conflict.sent, found=conflict.found,
    )


def _verification(row: ArcaIssuance) -> VerificationResponse | None:
    check = service.verification_of(row)
    if check is None:
        return None
    retry_failed_at = check.get("retry_failed_at")
    return VerificationResponse(
        outcome=check["outcome"], checked_at=check["checked_at"] + "Z", found=check.get("found") is not None,
        differences=check.get("differences", []),
        retry_failed_at=retry_failed_at + "Z" if retry_failed_at else None,
    )


def _issuance(row: ArcaIssuance) -> IssuanceResponse:
    printed = json.loads(row.request_json)["printed"]
    result = json.loads(row.arca_result_json) if row.arca_result_json else {}
    unresolved = row.state in UNRESOLVED_STATES
    return IssuanceResponse(
        id=row.id,
        environment=row.environment,
        invoice_type=row.invoice_type,
        point_of_sale=row.point_of_sale,
        number=row.number,
        number_text=f"{row.point_of_sale:05d}-{row.number:08d}",
        request_id=row.request_id,
        template_id=row.template_id,
        state=row.state,
        unresolved=unresolved,
        pdf_missing=row.state == "authorized" and row.invoice_id is None,
        issue_date=printed["issue_date"],
        client_name=printed["client_name"],
        currency=printed["currency"],
        total=printed["total"],
        rate=printed["rate"],
        total_ars=printed["total_ars"],
        cae=row.cae,
        cae_due_date=row.cae_due_date,
        error_code=row.error_code,
        error_message=row.error_message,
        observations=result.get("observations", []),
        resolution_note=row.resolution_note,
        invoice_id=row.invoice_id,
        created_at=_iso(row.created_at),
        sent_at=_iso(row.sent_at),
        resolved_at=_iso(row.resolved_at),
        resolve_after=_iso(service.resolvable_at(row)) if unresolved else None,
        conflict=_conflict(row),
        verification=_verification(row),
    )


def _preview(preview: service.Preview) -> PreviewResponse:
    client = service.printed_client(preview.template)
    return PreviewResponse(
        template_id=preview.template.id,
        invoice_type=preview.invoice_type,
        point_of_sale=preview.point_of_sale,
        number=preview.number,
        number_text=f"{preview.point_of_sale:05d}-{preview.number:08d}",
        issue_date=preview.issue_date.isoformat(),
        currency=preview.currency,
        total=f"{preview.total:.2f}",
        rate=f"{preview.rate:f}",
        rate_date=preview.rate_date.isoformat() if preview.rate_date else None,
        total_ars=f"{preview.total_ars:.2f}",
        service_from=preview.service_from.isoformat(),
        service_to=preview.service_to.isoformat(),
        payment_due=preview.payment_due.isoformat(),
        client_name=preview.template.client_name,
        client_id_label=client.id_label,
        client_id=client.id,
        client_iva_condition=client.iva_condition,
        client_country=client.country,
        payment_method=client.payment_method,
        description=preview.template.description,
        issuer_name=preview.issuer_name,
        issuer_address=preview.issuer_address,
        is_test=True,  # homologación only until Phase 9
        check=_check(preview.check),
        missing_issuer_fields=preview.missing_issuer_fields,
        blocked_by=preview.blocked_by.id if preview.blocked_by else None,
    )


def _fail(error: Exception) -> HTTPException:
    """IssuanceError and ArcaError as the API's usual {"detail": "..."} in Spanish."""
    if isinstance(error, service.IssuanceError):
        return HTTPException(status_code=_STATUS.get(type(error), status.HTTP_409_CONFLICT), detail=str(error))
    if isinstance(error, ProductionRefused):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tevildo todavía no emite facturas reales.")
    logger.warning("ARCA call failed during issuance: %s", error)
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=problem_text(error))


def _request(body: IssueBody) -> service.IssueRequest:
    return service.IssueRequest(template_id=body.template_id, issue_date=body.issue_date, amount=body.amount)


@router.post("/preview", response_model=PreviewResponse)
def preview_issue(
    body: IssueBody, db: Session = Depends(get_db), transport: ArcaTransport = Depends(get_arca_transport),
) -> PreviewResponse:
    """The invoice as it would be issued: ARCA's next number and rate, and the Monotributo projection."""
    require_enabled()
    credentials = ready_credentials()
    try:
        return _preview(service.preview(db, transport, credentials, _request(body)))
    except (service.IssuanceError, ArcaError) as error:
        raise _fail(error) from None


@router.post("", response_model=IssuanceResponse)
def issue_invoice(
    body: ConfirmBody,
    db: Session = Depends(get_db),
    transport: ArcaTransport = Depends(get_arca_transport),
    storage: Storage = Depends(get_storage),
) -> IssuanceResponse:
    """
    Ask ARCA to authorize the previewed invoice, once. 200 with the issuance in
    any outcome (authorized, rejected, unknown); 409 when nothing was sent
    because the preview is outdated, the sequence is blocked or the K
    acknowledgement is missing.
    """
    require_enabled()
    credentials = ready_credentials()
    try:
        issued = service.issue(
            db, transport, credentials, storage, _request(body),
            expected_number=body.expected_number, expected_rate=body.expected_rate, acknowledge_k=body.acknowledge_k,
        )
    except (service.IssuanceError, ArcaError) as error:
        raise _fail(error) from None
    return _issuance(issued)


@router.get("", response_model=list[IssuanceResponse])
def list_issuances(db: Session = Depends(get_db)) -> list[IssuanceResponse]:
    """Every issuance, unresolved first. Doesn't call ARCA."""
    return [_issuance(row) for row in service.list_issuances(db)]


@router.get("/{issuance_id}", response_model=IssuanceResponse)
def get_issuance(issuance_id: str, db: Session = Depends(get_db)) -> IssuanceResponse:
    row = db.get(ArcaIssuance, issuance_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No existe esa emisión.")
    return _issuance(row)


@router.post("/{issuance_id}/resolve", response_model=IssuanceResponse)
def resolve_issuance(
    issuance_id: str,
    db: Session = Depends(get_db),
    transport: ArcaTransport = Depends(get_arca_transport),
    storage: Storage = Depends(get_storage),
) -> IssuanceResponse:
    """"Consultar a ARCA": does invoice N exist? Never called automatically."""
    require_enabled()
    credentials = ready_credentials()
    try:
        return _issuance(service.resolve(db, transport, credentials, storage, issuance_id))
    except (service.IssuanceError, ArcaError) as error:
        raise _fail(error) from None


@router.post("/{issuance_id}/verify", response_model=IssuanceResponse)
def verify_issuance(
    issuance_id: str,
    db: Session = Depends(get_db),
    transport: ArcaTransport = Depends(get_arca_transport),
) -> IssuanceResponse:
    """"Verificar en ARCA": read an authorized invoice back and compare it with what was sent. Only reads."""
    require_enabled()
    credentials = ready_credentials()
    try:
        return _issuance(service.verify(db, transport, credentials, issuance_id))
    except (service.IssuanceError, ArcaError) as error:
        raise _fail(error) from None


@router.post("/{issuance_id}/dismiss", response_model=IssuanceResponse)
def dismiss_issuance(issuance_id: str, body: DismissBody, db: Session = Depends(get_db)) -> IssuanceResponse:
    """A conflict that isn't Tevildo's invoice: frees the sequence, keeping the note. Doesn't call ARCA."""
    try:
        return _issuance(service.dismiss(db, issuance_id, body.note))
    except service.IssuanceError as error:
        raise _fail(error) from None


@router.post("/{issuance_id}/complete", response_model=IssuanceResponse)
def complete_issuance(
    issuance_id: str, db: Session = Depends(get_db), storage: Storage = Depends(get_storage),
) -> IssuanceResponse:
    """"Completar": the PDF and the locked invoice of an authorized issuance. Doesn't call ARCA."""
    try:
        return _issuance(service.complete(db, storage, issuance_id))
    except service.IssuanceError as error:
        raise _fail(error) from None
