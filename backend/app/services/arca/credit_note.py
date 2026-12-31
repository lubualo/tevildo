"""
Cancelling an invoice Tevildo issued, with a credit note authorized by ARCA.

In plain terms: "anular" never edits or removes the invoice. It asks ARCA for a
second document, a nota de crédito for the whole amount, that names the
invoice. Once ARCA authorizes it, Tevildo saves it as a locked credit note
linked to the invoice, and from then on the invoice shows as "Anulada" and
stops counting where the rule says so (services/windows.py).

Only full cancellations, and only of invoices Tevildo itself issued: the
credit note is built from the invoice's own stored request, so its client,
currency, rate and amount can't differ from what ARCA authorized. An invoice
made on ARCA's website is cancelled there, and its credit note uploaded.

1. preview(): the credit note as it would be issued now, with ARCA's next
   number of its own sequence and what the Monotributo totals become.
2. issue(): checks again, then the same protocol as an invoice
   (issuance.record_and_send): the row is committed first, the request is
   sent once and never retried, an unclear answer is settled only by asking
   ARCA ("Consultar a ARCA"), and the PDF and the read-back follow the CAE.

Homologación only: production is refused before any call or row.
"""
import json
import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.arca_issuance import LIVE_STATES, ArcaIssuance
from app.models.invoice import CREDIT_NOTE, INVOICE, Invoice
from app.models.settings import UserSettings
from app.services.arca import wsfe, wsfex
from app.services.arca.credentials import ArcaCredentials
from app.services.arca.environment import ACTIVE_ENVIRONMENT, refuse_production
from app.services.arca.issuance import (
    MAX_DAYS_BACK,
    MISMATCH,
    ArcaSession,
    Clock,
    IssueRefused,
    NotFound,
    PreviewOutdated,
    SequenceBlocked,
    blocking_issuance,
    last_issued_date,
    missing_issuer_fields,
    naive,
    next_request_id,
    number_text,
    printed_document,
    printed_snapshot,
    record_and_send,
    utc_now,
    verification_of,
)
from app.services.arca.transport import ArcaTransport, Environment
from app.services.invoice_pdf import InvoiceDocument, day
from app.services.invoice_rules import credit_note_lock_problem
from app.services.issue_check import IssueCheck, load_cancellation_check
from app.services.storage import Storage
from app.services.windows import argentina_today


@dataclass(frozen=True)
class CreditNoteRequest:
    issuance_id: str  # of the invoice to cancel
    issue_date: date


@dataclass(frozen=True)
class CreditNotePreview:
    cancels: ArcaIssuance  # the invoice's issuance
    # What the invoice printed: the credit note repeats its client, its item and its amounts
    invoice: InvoiceDocument
    number: int  # ARCA's next credit note number at the invoice's punto de venta
    issue_date: date
    # Nota de crédito C: its own date (ARCA wants a due date and not an earlier one). E: none.
    payment_due: date | None
    rate_date: date | None  # E: the day the invoice's rate is from; the credit note carries the same rate
    check: IssueCheck  # the Monotributo figures without and with the cancellation
    issuer_name: str | None  # as Ajustes has them now
    issuer_address: str | None
    missing_issuer_fields: list[str]  # Spanish labels; issuing needs them all
    blocked_by: ArcaIssuance | None  # an unresolved credit note on this sequence
    # The invoice's read-back found a difference with ARCA: shown as a warning, it doesn't stop the cancellation
    invoice_mismatch: bool


def live_credit_note(db: Session, issuance_id: str) -> ArcaIssuance | None:
    """The credit note of that invoice that is authorized or may still be: at most one (a unique index)."""
    return db.scalars(select(ArcaIssuance).where(
        ArcaIssuance.cancels_issuance_id == issuance_id, ArcaIssuance.state.in_(LIVE_STATES),
    )).first()


def cancellation_problem(db: Session, issuance: ArcaIssuance) -> str | None:
    """Why this issuance can't be cancelled with a credit note at all (None when it can). User-facing, Spanish."""
    if issuance.document_kind != INVOICE:
        return "Una nota de crédito no se anula con otra nota de crédito."
    if issuance.state != "authorized":
        return "Solo se anula una factura que ARCA autorizó."
    if issuance.invoice_id is None:
        return "A esta factura le falta el PDF: completala antes de anularla."
    linked = db.scalars(select(Invoice).where(Invoice.cancels_invoice_id == issuance.invoice_id)).first()
    if linked is not None:
        return f"Esta factura ya tiene una nota de crédito ({linked.invoice_number or 'sin número'})."
    credit_note = live_credit_note(db, issuance.id)
    if credit_note is not None and credit_note.state == "authorized":
        return "ARCA ya autorizó una nota de crédito para esta factura: completala en Emisiones."
    return None


def can_cancel(db: Session, issuance: ArcaIssuance) -> bool:
    """Whether "Anular con nota de crédito" applies right now: nothing prevents it and none is under way."""
    return cancellation_problem(db, issuance) is None and live_credit_note(db, issuance.id) is None


def check_credit_note_date(
    invoice_type: str, issue_date: date, today: date, invoice_date: date, last_issued: date | None = None,
) -> None:
    """
    Today or earlier, as far back as ARCA takes it (WSFEXv1 1500, WSFEv1 10016),
    never before the invoice it cancels (WSFEXv1 2052, WSFEv1 10210) nor, for
    C, before the last credit note of the punto de venta (10016).
    """
    if issue_date > today:
        raise IssueRefused("La fecha de la nota de crédito no puede ser posterior a hoy.")
    days = MAX_DAYS_BACK[invoice_type]
    if issue_date < today - timedelta(days=days):
        raise IssueRefused(f"ARCA acepta notas de crédito {invoice_type} con fecha de hasta {days} días atrás.")
    if issue_date < invoice_date:
        raise IssueRefused(
            f"La nota de crédito no puede tener fecha anterior a la de la factura que anula ({day(invoice_date)})."
        )
    if last_issued and issue_date < last_issued:
        raise IssueRefused(
            f"La fecha no puede ser anterior a la de la última nota de crédito {invoice_type} de ese punto de venta "
            f"({day(last_issued)})."
        )


def _target(
    db: Session, issuance_id: str, credentials: ArcaCredentials, environment: Environment,
) -> ArcaIssuance:
    """The invoice's issuance, if it can be cancelled in this environment by this taxpayer."""
    target = db.get(ArcaIssuance, issuance_id)
    if target is None:
        raise NotFound("No existe esa emisión.")
    if target.environment != environment.value:
        raise IssueRefused("Esa factura se emitió en otro ambiente de ARCA.")
    problem = cancellation_problem(db, target)
    if problem:
        raise IssueRefused(problem)
    # The credit note names the invoice under the certificate's CUIT. Under
    # another one ARCA may authorize it with only a remark (WSFEv1 10041).
    if printed_document(target).issuer_cuit != credentials.cuit:
        raise IssueRefused("Esa factura se emitió con otro CUIT: el certificado de ARCA de este servidor no la puede anular.")
    return target


def _draft(
    db: Session, arca: ArcaSession, target: ArcaIssuance, request: CreditNoteRequest, today: date, now: datetime,
) -> CreditNotePreview:
    environment = arca.environment
    invoice = printed_document(target)
    invoice_row = db.get(Invoice, target.invoice_id)
    # WSFEv1 10016: a credit note C can't be dated before the last one of its sequence
    last_issued = (
        last_issued_date(db, environment, target.invoice_type, target.point_of_sale, CREDIT_NOTE)
        if target.invoice_type == "C" else None
    )
    check_credit_note_date(target.invoice_type, request.issue_date, today, invoice.issue_date, last_issued)
    # The rule an uploaded credit note is locked under holds for an issued one too
    problem = credit_note_lock_problem(
        SimpleNamespace(
            invoice_type=invoice_row.invoice_type, currency=invoice_row.currency,
            total_original=invoice_row.total_original, total_ars=invoice_row.total_ars,
            issue_date=request.issue_date.isoformat(),
        ),
        invoice_row,
    )
    if problem:
        raise IssueRefused(problem)
    number = arca.last_number(target.point_of_sale, CREDIT_NOTE) + 1
    settings = db.scalars(select(UserSettings)).first()
    check = verification_of(target)
    return CreditNotePreview(
        cancels=target,
        invoice=invoice,
        number=number,
        issue_date=request.issue_date,
        payment_due=request.issue_date if target.invoice_type == "C" else None,
        rate_date=(
            date.fromisoformat(invoice_row.fx_date) if target.invoice_type == "E" and invoice_row.fx_date else None
        ),
        check=load_cancellation_check(
            db, today, invoice_row.id, request.issue_date, invoice_row.total_ars, naive(now),
        ),
        issuer_name=settings.company_name if settings else None,
        issuer_address=settings.issuer_address if settings else None,
        missing_issuer_fields=missing_issuer_fields(settings),
        blocked_by=blocking_issuance(db, environment, target.invoice_type, target.point_of_sale, CREDIT_NOTE),
        invoice_mismatch=check is not None and check["outcome"] == MISMATCH,
    )


def preview(
    db: Session, transport: ArcaTransport, credentials: ArcaCredentials, request: CreditNoteRequest,
    clock: Clock = utc_now, environment: Environment = ACTIVE_ENVIRONMENT,
) -> CreditNotePreview:
    """The credit note as it would be issued now. Reads from ARCA, writes only the call log."""
    refuse_production(environment)
    target = _target(db, request.issuance_id, credentials, environment)
    now = clock()
    arca = ArcaSession(db, transport, credentials, environment, target.invoice_type)
    return _draft(db, arca, target, request, argentina_today(now), now)


def _document(
    draft: CreditNotePreview, environment: Environment, settings: UserSettings, credentials: ArcaCredentials,
) -> dict:
    """What the credit note's PDF shows besides the CAE, as stored JSON: the invoice's own, under a new heading."""
    target = draft.cancels
    document = replace(
        draft.invoice,
        is_test=environment is Environment.HOMOLOGACION,
        number=draft.number,
        issue_date=draft.issue_date,
        issuer_name=settings.company_name,
        issuer_cuit=credentials.cuit,
        issuer_address=settings.issuer_address,
        gross_income_id=settings.gross_income_id,
        activity_start=date.fromisoformat(settings.activity_start_date),
        payment_method=None,  # not sent for a credit note (WSFEXv1 1620)
        payment_due=draft.payment_due,
        document_kind=CREDIT_NOTE,
        cancels_number=number_text(target.point_of_sale, target.number),
        cancels_date=draft.invoice.issue_date,
    )
    return printed_snapshot(document)


def _arca_request(draft: CreditNotePreview, request_id: int | None, credentials: ArcaCredentials) -> dict:
    target = draft.cancels
    sent = json.loads(target.request_json)["arca"]
    if target.invoice_type == "E":
        return wsfex.build_credit_note(wsfex.NotaCreditoE(
            request_id=request_id, point_of_sale=target.point_of_sale, number=draft.number,
            issue_date=draft.issue_date, issuer_cuit=credentials.cuit, invoice=sent,
        ))
    return wsfe.build_credit_note(wsfe.NotaCreditoC(
        point_of_sale=target.point_of_sale, number=draft.number, issue_date=draft.issue_date,
        issuer_cuit=credentials.cuit, invoice=sent,
    ))


def issue(
    db: Session, transport: ArcaTransport, credentials: ArcaCredentials, storage: Storage,
    request: CreditNoteRequest, expected_number: int,
    clock: Clock = utc_now, environment: Environment = ACTIVE_ENVIRONMENT,
) -> ArcaIssuance:
    """
    Ask ARCA to authorize the previewed credit note, once. Returns its issuance
    in its new state: authorized (with the locked credit note, unless the PDF
    failed), rejected or unknown. Raises IssuanceError before sending anything
    if the invoice can't be cancelled, the preview is outdated or the sequence
    is blocked.
    """
    refuse_production(environment)
    target = _target(db, request.issuance_id, credentials, environment)
    now = clock()
    arca = ArcaSession(db, transport, credentials, environment, target.invoice_type)
    draft = _draft(db, arca, target, request, argentina_today(now), now)

    if draft.blocked_by is not None:
        raise SequenceBlocked(draft.blocked_by)
    if draft.missing_issuer_fields:
        raise IssueRefused(f"Completá en Ajustes: {', '.join(draft.missing_issuer_fields)}.")
    if draft.number != expected_number:
        raise PreviewOutdated(
            f"ARCA ya no espera el número {expected_number} sino el {draft.number}. Revisá la vista previa de nuevo."
        )

    request_id = next_request_id(db, arca, environment) if target.invoice_type == "E" else None
    settings = db.scalars(select(UserSettings)).first()
    arca_request = _arca_request(draft, request_id, credentials)
    issuance = ArcaIssuance(
        id=str(uuid.uuid4()),
        environment=environment.value,
        invoice_type=target.invoice_type,
        point_of_sale=target.point_of_sale,
        number=draft.number,
        request_id=request_id,
        template_id=target.template_id,
        document_kind=CREDIT_NOTE,
        cancels_issuance_id=target.id,
        request_json=json.dumps({
            "arca": arca_request, "printed": _document(draft, environment, settings, credentials),
            "rate_date": draft.rate_date.isoformat() if draft.rate_date else None,
        }, ensure_ascii=False),
        state="pending",
        created_at=naive(now),
    )
    return record_and_send(db, arca, storage, issuance, arca_request, clock)
