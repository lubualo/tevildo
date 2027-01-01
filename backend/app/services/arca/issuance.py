"""
Issuing an invoice through ARCA, without ever issuing it twice or losing one.

In plain terms: Tevildo writes down "I'm about to ask ARCA for invoice C
0003-00000008" before asking, sends the request exactly once, and if it doesn't
learn the answer it asks ARCA "did you authorize 0003-00000008?" before
anything else can be issued on that sequence.

1. preview(): the invoice a template would make today, with ARCA's next
   number, ARCA's exchange rate (Factura E) and the Monotributo projection.
2. issue(): checks again with ARCA (number and rate must not have moved),
   commits an arca_issuance row in state "pending" (the partial unique index
   allows one unresolved row per sequence: that is the lock), then commits
   sent_at, then sends the request once. Authorized: the CAE is committed at
   once, then complete() makes the PDF and the locked invoice. Refused: the
   number was not used. No clear answer: "unknown", and nothing else happens.
3. resolve(): only when asked, never automatically. Asks ARCA for invoice N
   itself: found and identical -> authorized; not found and ARCA's last number
   is below N -> not_issued; anything else -> conflict, for a person to look at.
4. dismiss(): a conflict leaves only by asking again or by this, with a note.
5. complete(): the PDF and the invoice from the stored data, if they're missing.
6. verify(): reads an authorized invoice back from ARCA and notes whether it
   is what was sent (type, number, date, client, currency, total, rate, CAE).
   issue() does it once by itself; it is a read, so it may be repeated. It
   never changes the invoice: a difference is shown for a person to look at.

Every state change is a compare-and-set UPDATE, so two requests racing on the
same row can't both win. Homologación only: production is refused at every layer.

A credit note goes through the same steps (services/arca/credit_note.py makes
its preview and its request; record_and_send() and everything after it are
shared). ARCA numbers credit notes apart, so an issuance's sequence is its
environment, type, punto de venta and kind.
"""
import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import MISSING, asdict, dataclass, fields
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.arca_issuance import UNRESOLVED_STATES, ArcaIssuance
from app.models.invoice import CREDIT_NOTE, INVOICE, Invoice
from app.models.invoice_template import InvoiceTemplate
from app.models.settings import UserSettings
from app.models.stored_file import StoredFile
from app.services.arca import wsfe, wsfex
from app.services.arca.authorization import AuthorizeAnswer, FoundInvoice, Verdict
from app.services.arca.codes import NO_DOCUMENT, arca_codes
from app.services.arca.credentials import ArcaCredentials
from app.services.arca.environment import ACTIVE_ENVIRONMENT, refuse_production
from app.services.arca.errors import ArcaError, ArcaRejected
from app.services.arca.request_log import record_calls
from app.services.arca.tickets import forget_ticket, get_ticket
from app.services.arca.transport import ArcaTransport, Environment, Service
from app.services.arca.wsaa import AccessTicket
from app.services.invoice_pdf import ENGLISH, InvoiceDocument, day, render_invoice
from app.services.issue_check import IssueCheck, load_issue_check
from app.services.storage import Storage, StorageError, sha256_hex
from app.services.windows import add_months, argentina_today

logger = logging.getLogger(__name__)

# Asking ARCA too soon after sending could catch it still processing the request
RESOLVE_WAIT = timedelta(minutes=2)
# How old an invoice date ARCA accepts (WSFEXv1 1500: N-5; WSFEv1 10016,
# services: N-10). Future dates are allowed by ARCA but not by Tevildo
# (decided 2026-12-20): the rate rule changes for them.
MAX_DAYS_BACK = {"E": 5, "C": 10}
# How far before the invoice date to look for ARCA's last exchange rate
# (weekends and holidays have none)
RATE_LOOKBACK_DAYS = 10
ISSUED_STATUS = "ISSUED"
FX_SOURCE = "ARCA"
CENTS = Decimal("0.01")
PDF_TYPE = "application/pdf"
MIN_NOTE_LENGTH = 10
# What reading an authorized invoice back found
VERIFIED, MISMATCH, UNREADABLE = "verified", "mismatch", "failed"
_SERVICES = {"E": Service.WSFEX, "C": Service.WSFE}
_MODULES = {"E": wsfex, "C": wsfe}
_NOUNS = {INVOICE: "factura", CREDIT_NOTE: "nota de crédito"}  # both feminine: the sentences below rely on it
_TICKET_REFUSED = {"E": wsfex.TICKET_REFUSED, "C": wsfe.TICKET_REFUSED}
_ISSUER_FIELDS = {
    "company_name": "razón social",
    "issuer_address": "domicilio comercial",
    "gross_income_id": "ingresos brutos",
    "activity_start_date": "inicio de actividades",
}


# --- Errors (messages in Spanish: they are shown as they are) ----------------

class IssuanceError(Exception):
    """The request can't go on. The message is for the user."""


class IssueRefused(IssuanceError):
    """The invoice as asked can't be issued (date, template, issuer data...)."""


class SequenceBlocked(IssuanceError):
    def __init__(self, issuance: ArcaIssuance) -> None:
        super().__init__(
            f"Primero resolvé la {noun(issuance)} {issuance.invoice_type} "
            f"{number_text(issuance.point_of_sale, issuance.number)}: todavía no se sabe si ARCA la autorizó."
        )
        self.issuance_id = issuance.id


class PreviewOutdated(IssuanceError):
    """ARCA's number or rate is no longer the one previewed."""


class AcknowledgementRequired(IssuanceError):
    pass


class NotResolvable(IssuanceError):
    """The issuance isn't in a state this action applies to, or it's too soon."""


class NotFound(IssuanceError):
    pass


# --- What is issued -----------------------------------------------------------

@dataclass(frozen=True)
class IssueRequest:
    template_id: str
    issue_date: date
    amount: Decimal  # in the template's currency


@dataclass(frozen=True)
class Preview:
    template: InvoiceTemplate
    invoice_type: str
    point_of_sale: int
    number: int
    issue_date: date
    currency: str
    total: Decimal
    rate: Decimal  # 1 for pesos
    rate_date: date | None  # Factura E: the day ARCA's rate is from
    total_ars: Decimal
    service_from: date
    service_to: date
    payment_due: date
    check: IssueCheck
    issuer_name: str | None  # as Ajustes has them now
    issuer_address: str | None
    missing_issuer_fields: list[str]  # Spanish labels; issuing needs them all
    blocked_by: ArcaIssuance | None  # an unresolved issuance on this sequence


@dataclass(frozen=True)
class PrintedClient:
    """How an invoice identifies its client, besides the name and the address."""
    id_label: str
    id: str | None
    iva_condition: str | None  # Factura C
    country: str | None  # Factura E
    payment_method: str | None  # Factura E


Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def naive(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def number_text(point_of_sale: int, number: int) -> str:
    return f"{point_of_sale:05d}-{number:08d}"


def noun(issuance: ArcaIssuance) -> str:
    """What the issuance is, for the messages: "factura" or "nota de crédito"."""
    return _NOUNS[issuance.document_kind]


def ars_total(total: Decimal, rate: Decimal) -> Decimal:
    return (total * rate).quantize(CENTS, ROUND_HALF_UP)


def service_period(rule: str, issue_date: date) -> tuple[date, date]:
    """previous_month: the whole month before the invoice's; current_month: the invoice's month."""
    month_start = issue_date.replace(day=1)
    start = add_months(month_start, -1) if rule == "previous_month" else month_start
    return start, add_months(start, 1) - timedelta(days=1)


def check_issue_date(invoice_type: str, issue_date: date, today: date, last_issued: date | None = None) -> None:
    if issue_date > today:
        raise IssueRefused("La fecha de la factura no puede ser posterior a hoy.")
    days = MAX_DAYS_BACK[invoice_type]
    if issue_date < today - timedelta(days=days):
        raise IssueRefused(f"ARCA acepta facturas {invoice_type} con fecha de hasta {days} días atrás.")
    if last_issued and issue_date < last_issued:
        raise IssueRefused(
            f"La fecha no puede ser anterior a la de la última factura {invoice_type} de ese punto de venta "
            f"({day(last_issued)})."
        )


def missing_issuer_fields(settings: UserSettings | None) -> list[str]:
    return [label for name, label in _ISSUER_FIELDS.items() if not (settings and getattr(settings, name))]


def _template(db: Session, template_id: str) -> InvoiceTemplate:
    template = db.get(InvoiceTemplate, template_id)
    if template is None:
        raise NotFound("No existe esa plantilla.")
    if template.archived_at is not None:
        raise IssueRefused("La plantilla está archivada.")
    return template


def blocking_issuance(
    db: Session, environment: Environment, invoice_type: str, point_of_sale: int, document_kind: str = INVOICE,
) -> ArcaIssuance | None:
    """The unresolved issuance of that sequence, if there is one: nothing else is issued on it meanwhile."""
    return db.scalars(select(ArcaIssuance).where(
        ArcaIssuance.environment == environment.value,
        ArcaIssuance.invoice_type == invoice_type,
        ArcaIssuance.point_of_sale == point_of_sale,
        ArcaIssuance.document_kind == document_kind,
        ArcaIssuance.state.in_(UNRESOLVED_STATES),
    )).first()


def last_issued_date(
    db: Session, environment: Environment, invoice_type: str, point_of_sale: int, document_kind: str = INVOICE,
) -> date | None:
    """Date of the newest document Tevildo got authorized on this sequence."""
    rows = db.scalars(select(ArcaIssuance.request_json).where(
        ArcaIssuance.environment == environment.value,
        ArcaIssuance.invoice_type == invoice_type,
        ArcaIssuance.point_of_sale == point_of_sale,
        ArcaIssuance.document_kind == document_kind,
        ArcaIssuance.state == "authorized",
    ).order_by(ArcaIssuance.number.desc()).limit(1)).all()
    return date.fromisoformat(json.loads(rows[0])["printed"]["issue_date"]) if rows else None


class ArcaSession:
    """One ARCA service as one issuance sees it: the ticket, the logging, the refusal handling."""

    def __init__(
        self, db: Session, transport: ArcaTransport, credentials: ArcaCredentials,
        environment: Environment, invoice_type: str,
    ) -> None:
        refuse_production(environment)
        self.db, self.transport, self.credentials = db, transport, credentials
        self.environment, self.invoice_type = environment, invoice_type
        self.service = _SERVICES[invoice_type]
        self.module = _MODULES[invoice_type]
        self.ticket: AccessTicket = get_ticket(db, transport, environment, self.service, credentials)

    def log(self, call) -> None:
        record_calls(self.db, [call])

    def ask(self, operation: Callable[..., Any], *arguments, **options) -> Any:
        """A read: on a refused ticket, forget it so the next question logs in again."""
        try:
            return operation(
                self.transport, self.environment, self.ticket, self.credentials.cuit, *arguments, self.log, **options
            )
        except ArcaRejected as error:
            if error.code == _TICKET_REFUSED[self.invoice_type]:
                forget_ticket(self.db, self.environment, self.service, self.ticket)
            raise

    def last_number(self, point_of_sale: int, document_kind: str = INVOICE) -> int:
        """ARCA's last number of that sequence: invoices and credit notes are numbered apart."""
        return self.ask(
            self.module.last_number, point_of_sale, voucher_type=self.module.VOUCHER_TYPES[document_kind]
        )

    def find(self, issuance: ArcaIssuance) -> FoundInvoice | None:
        """What ARCA has under the issuance's own type and number."""
        return self.ask(
            self.module.find, issuance.point_of_sale, issuance.number,
            voucher_type=self.module.VOUCHER_TYPES[issuance.document_kind],
        )

    def rate_before(self, issue_date: date) -> tuple[Decimal, date]:
        """ARCA's dollar rate of the last day with one before the invoice date (WSFEXv1 2053)."""
        for back in range(1, RATE_LOOKBACK_DAYS + 1):
            on = issue_date - timedelta(days=back)
            rate = self.ask(wsfex.exchange_rate, on)
            if rate is not None:
                return rate, on
        raise IssueRefused(
            f"ARCA no tiene cotización del dólar en los {RATE_LOOKBACK_DAYS} días anteriores a la fecha de la factura."
        )


def _draft(
    db: Session, arca: ArcaSession, template: InvoiceTemplate, request: IssueRequest, today: date, now: datetime
) -> Preview:
    environment = arca.environment
    # WSFEv1 10016: a Factura C can't be dated before the last one of its sequence
    last_issued = (
        last_issued_date(db, environment, template.invoice_type, template.point_of_sale)
        if template.invoice_type == "C" else None
    )
    check_issue_date(template.invoice_type, request.issue_date, today, last_issued)
    number = arca.last_number(template.point_of_sale) + 1
    if template.invoice_type == "E":
        rate, rate_date = arca.rate_before(request.issue_date)
    else:
        rate, rate_date = Decimal(1), None
    total = request.amount.quantize(CENTS)
    total_ars = ars_total(total, rate)
    service_from, service_to = service_period(template.service_period, request.issue_date)
    settings = db.scalars(select(UserSettings)).first()
    return Preview(
        template=template,
        invoice_type=template.invoice_type,
        point_of_sale=template.point_of_sale,
        number=number,
        issue_date=request.issue_date,
        currency=template.currency,
        total=total,
        rate=rate,
        rate_date=rate_date,
        total_ars=total_ars,
        service_from=service_from,
        service_to=service_to,
        payment_due=request.issue_date + timedelta(days=template.payment_days),
        check=load_issue_check(db, today, request.issue_date, total_ars, naive(now)),
        issuer_name=settings.company_name if settings else None,
        issuer_address=settings.issuer_address if settings else None,
        missing_issuer_fields=missing_issuer_fields(settings),
        blocked_by=blocking_issuance(db, environment, template.invoice_type, template.point_of_sale),
    )


def preview(
    db: Session, transport: ArcaTransport, credentials: ArcaCredentials, request: IssueRequest,
    clock: Clock = utc_now, environment: Environment = ACTIVE_ENVIRONMENT,
) -> Preview:
    """The invoice as it would be issued now. Reads from ARCA, writes only the call log."""
    refuse_production(environment)
    template = _template(db, request.template_id)
    now = clock()
    arca = ArcaSession(db, transport, credentials, environment, template.invoice_type)
    return _draft(db, arca, template, request, argentina_today(now), now)


# --- The request and the printed copy -------------------------------------------

def _code_name(codes, code_id: int | None) -> str | None:
    return next((code.name for code in codes if code.id == code_id), None)


def printed_client(template: InvoiceTemplate) -> PrintedClient:
    codes = arca_codes()
    if template.invoice_type == "E":
        return PrintedClient(
            id_label="Tax ID" if template.language == ENGLISH else "ID impositivo",
            id=template.client_tax_id,
            iva_condition=None,
            country=_code_name(codes.countries, template.client_country),
            payment_method=wsfex.PAYMENT_METHOD,
        )
    return PrintedClient(
        id_label=_code_name(codes.doc_types, template.doc_type) or "Documento",
        id=None if template.doc_type == NO_DOCUMENT else template.doc_number,
        iva_condition=_code_name(codes.iva_conditions, template.iva_condition),
        country=None,
        payment_method=None,
    )


def _document(draft: Preview, environment: Environment, settings: UserSettings, credentials: ArcaCredentials) -> dict:
    """What the PDF shows besides the CAE, as stored JSON (rebuilds the PDF deterministically)."""
    template, client = draft.template, printed_client(draft.template)
    if template.invoice_type == "E":
        qr_doc_type = qr_doc_number = None
        notes = (
            f"Service period: {day(draft.service_from)} to {day(draft.service_to)}" if template.language == ENGLISH
            else f"Período facturado: {day(draft.service_from)} al {day(draft.service_to)}"
        )
    else:
        qr_doc_type, qr_doc_number = template.doc_type, (0 if client.id is None else int(client.id))
        notes = None
    document = InvoiceDocument(
        is_test=environment is Environment.HOMOLOGACION,
        invoice_type=template.invoice_type,
        point_of_sale=draft.point_of_sale,
        number=draft.number,
        issue_date=draft.issue_date,
        issuer_name=settings.company_name,
        issuer_cuit=credentials.cuit,
        issuer_address=settings.issuer_address,
        gross_income_id=settings.gross_income_id,
        activity_start=date.fromisoformat(settings.activity_start_date),
        client_name=template.client_name,
        client_address=template.client_address,
        client_id_label=client.id_label,
        client_id=client.id,
        client_iva_condition=client.iva_condition,
        client_country=client.country,
        payment_method=client.payment_method,
        description=template.description,
        service_from=draft.service_from,
        service_to=draft.service_to,
        payment_due=draft.payment_due,
        currency=draft.currency,
        total=draft.total,
        rate=draft.rate,
        total_ars=draft.total_ars,
        language=template.language,
        notes=notes,
        cae="0",  # placeholder, not stored: the CAE comes from ARCA's answer
        cae_due_date=draft.issue_date,
        qr_doc_type=qr_doc_type,
        qr_doc_number=qr_doc_number,
    )
    return printed_snapshot(document)


def printed_snapshot(document: InvoiceDocument) -> dict:
    """The document as stored JSON, without the CAE (that comes from ARCA's answer)."""
    printed = {name: value for name, value in asdict(document).items() if name not in ("cae", "cae_due_date")}
    return json.loads(json.dumps(printed, default=str))


def printed_document(issuance: ArcaIssuance) -> InvoiceDocument:
    """What an authorized issuance prints, from its stored snapshot and ARCA's CAE."""
    printed = json.loads(issuance.request_json)["printed"]
    values: dict[str, Any] = {}
    for field in fields(InvoiceDocument):
        if field.name in ("cae", "cae_due_date"):
            continue
        if field.name not in printed and field.default is not MISSING:
            continue  # stored before the field existed: its default says what it meant
        value = printed[field.name]
        if value is not None and field.type in (date, date | None):
            value = date.fromisoformat(value)
        elif field.type is Decimal:
            value = Decimal(value)
        values[field.name] = value
    return InvoiceDocument(
        **values, cae=issuance.cae, cae_due_date=date.fromisoformat(issuance.cae_due_date)
    )


def _arca_request(draft: Preview, request_id: int | None, notes: str | None) -> dict:
    template = draft.template
    if template.invoice_type == "E":
        return wsfex.build_request(wsfex.FacturaE(
            request_id=request_id,
            point_of_sale=draft.point_of_sale,
            number=draft.number,
            issue_date=draft.issue_date,
            total=draft.total,
            rate=draft.rate,
            country=template.client_country,
            client_name=template.client_name,
            client_address=template.client_address,
            client_tax_id=template.client_tax_id,
            language=template.language,
            description=template.description,
            payment_date=draft.payment_due,
            commercial_notes=notes or "",
        ))
    no_document = template.doc_type == NO_DOCUMENT
    return wsfe.build_request(wsfe.FacturaC(
        point_of_sale=draft.point_of_sale,
        number=draft.number,
        issue_date=draft.issue_date,
        total=draft.total,
        doc_type=template.doc_type,
        doc_number=0 if no_document else int(template.doc_number),
        iva_condition=template.iva_condition,
        service_from=draft.service_from,
        service_to=draft.service_to,
        payment_due=draft.payment_due,
    ))


def next_request_id(db: Session, arca: ArcaSession, environment: Environment) -> int:
    """Above both ARCA's last Id and every Id Tevildo ever recorded: never reused."""
    from_arca = arca.ask(wsfex.last_request_id)
    recorded = db.scalar(
        select(func.max(ArcaIssuance.request_id)).where(ArcaIssuance.environment == environment.value)
    ) or 0
    return max(from_arca, recorded) + 1


# --- State changes ----------------------------------------------------------------

def _transition(db: Session, issuance_id: str, from_states: tuple[str, ...], *conditions, **values) -> bool:
    """Compare-and-set: changes the row only if it is still in one of `from_states`. Commits."""
    result = db.execute(
        update(ArcaIssuance)
        .where(ArcaIssuance.id == issuance_id, ArcaIssuance.state.in_(from_states), *conditions)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return result.rowcount == 1


def _answer_json(answer: AuthorizeAnswer) -> str:
    return json.dumps({
        "answer": answer.raw,
        "observations": [asdict(message) for message in answer.observations],
        "errors": [asdict(message) for message in answer.errors],
    }, ensure_ascii=False, default=str)


def _record_answer(db: Session, issuance: ArcaIssuance, answer: AuthorizeAnswer, now: datetime) -> None:
    problem = answer.first_problem
    values: dict[str, Any] = {"arca_result_json": _answer_json(answer)}
    if answer.verdict is Verdict.AUTHORIZED:
        values |= {
            "state": "authorized", "cae": answer.cae,
            "cae_due_date": answer.cae_due_date.isoformat() if answer.cae_due_date else None,
            "resolved_at": naive(now),
        }
    elif answer.verdict is Verdict.REJECTED:
        values |= {"state": "rejected", "resolved_at": naive(now)}
    else:
        values |= {"state": "unknown"}
    if answer.verdict is not Verdict.AUTHORIZED and problem:
        values |= {"error_code": problem.code, "error_message": problem.message}
    if not _transition(db, issuance.id, ("pending",), **values):  # nothing else moves a sent pending row
        logger.error("ARCA answered issuance %s, but it was no longer pending", issuance.id)
    db.refresh(issuance)


def issue(
    db: Session, transport: ArcaTransport, credentials: ArcaCredentials, storage: Storage,
    request: IssueRequest, expected_number: int, expected_rate: Decimal | None, acknowledge_k: bool,
    clock: Clock = utc_now, environment: Environment = ACTIVE_ENVIRONMENT,
) -> ArcaIssuance:
    """
    Ask ARCA to authorize the previewed invoice, once. Returns the issuance in
    its new state: authorized (with the invoice, unless the PDF failed),
    rejected or unknown. Raises IssuanceError before sending anything if the
    preview is outdated, the sequence is blocked or an acknowledgement is missing.
    """
    refuse_production(environment)
    template = _template(db, request.template_id)
    now = clock()
    arca = ArcaSession(db, transport, credentials, environment, template.invoice_type)
    draft = _draft(db, arca, template, request, argentina_today(now), now)

    if draft.blocked_by is not None:
        raise SequenceBlocked(draft.blocked_by)
    if draft.missing_issuer_fields:
        raise IssueRefused(f"Completá en Ajustes: {', '.join(draft.missing_issuer_fields)}.")
    if draft.number != expected_number:
        raise PreviewOutdated(
            f"ARCA ya no espera el número {expected_number} sino el {draft.number}. Revisá la vista previa de nuevo."
        )
    if draft.invoice_type == "E" and draft.rate != expected_rate:
        raise PreviewOutdated("La cotización de ARCA cambió. Revisá la vista previa de nuevo.")
    if draft.check.exceeds_k and not acknowledge_k:
        raise AcknowledgementRequired(
            "Esta factura haría pasar el total de los últimos 12 meses por encima del límite de la categoría K. "
            "Confirmá que lo sabés para emitirla."
        )

    request_id = next_request_id(db, arca, environment) if draft.invoice_type == "E" else None
    settings = db.scalars(select(UserSettings)).first()
    printed = _document(draft, environment, settings, credentials)
    arca_request = _arca_request(draft, request_id, printed["notes"])

    issuance = ArcaIssuance(
        id=str(uuid.uuid4()),
        environment=environment.value,
        invoice_type=draft.invoice_type,
        point_of_sale=draft.point_of_sale,
        number=draft.number,
        request_id=request_id,
        template_id=template.id,
        request_json=json.dumps({
            "arca": arca_request, "printed": printed,
            "rate_date": draft.rate_date.isoformat() if draft.rate_date else None,
        }, ensure_ascii=False),
        state="pending",
        created_at=naive(now),
    )
    return record_and_send(db, arca, storage, issuance, arca_request, clock)


def record_and_send(
    db: Session, arca: ArcaSession, storage: Storage, issuance: ArcaIssuance, arca_request: dict, clock: Clock,
) -> ArcaIssuance:
    """
    The part of the protocol an invoice and a credit note share: record the new
    `pending` row, send its request to ARCA exactly once, and keep whatever
    came back. `arca_request` must be the one stored in the row.
    """
    refuse_production(arca.environment)
    sequence = (arca.environment, issuance.invoice_type, issuance.point_of_sale, issuance.document_kind)

    # 1. Write down "about to issue number N", and commit it before anything is sent
    db.add(issuance)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        blocking = blocking_issuance(db, *sequence)
        if blocking is not None:
            raise SequenceBlocked(blocking) from None
        raise PreviewOutdated("Otra emisión tomó ese número o ese Id justo ahora. Revisá la vista previa de nuevo.") from None

    # 2. Mark it sent. resolve() marks an unsent row not_issued with the same
    #    condition, so only one of them can win: nothing is sent if resolve did.
    if not _transition(db, issuance.id, ("pending",), ArcaIssuance.sent_at.is_(None), sent_at=naive(clock())):
        raise NotResolvable("La emisión ya no está pendiente: no se envió nada.")
    db.refresh(issuance)

    # 3. Send once, and record what came back
    answer = arca.module.authorize(
        arca.transport, arca.environment, arca.ticket, arca.credentials.cuit, arca_request, arca.log,
    )
    if answer.ticket_refused:
        forget_ticket(db, arca.environment, arca.service, arca.ticket)
    _record_answer(db, issuance, answer, clock())

    if issuance.state == "authorized":
        _complete_quietly(db, storage, issuance, clock)
        _read_back_quietly(db, arca, issuance, clock)
    return issuance


# --- After the CAE: the PDF and the locked invoice ----------------------------

def _storage_key(issuance: ArcaIssuance) -> str:
    return f"invoices/{issuance.created_at:%Y}/{issuance.created_at:%m}/{issuance.id}.pdf"


def _store_pdf(storage: Storage, key: str, pdf: bytes) -> bytes:
    """Write-once. If an earlier attempt already stored it, that copy is the one kept."""
    try:
        storage.put(key, pdf, PDF_TYPE)
        return pdf
    except StorageError:
        if storage.exists(key):
            return storage.get(key)
        raise


def complete(db: Session, storage: Storage, issuance_id: str, clock: Clock = utc_now) -> ArcaIssuance:
    """The PDF and the locked invoice of an authorized issuance, if they don't exist yet. Idempotent."""
    issuance = db.get(ArcaIssuance, issuance_id)
    if issuance is None:
        raise NotFound("No existe esa emisión.")
    if issuance.state != "authorized":
        raise NotResolvable(f"Solo una {noun(issuance)} autorizada por ARCA tiene PDF.")
    if issuance.invoice_id is not None:
        return issuance

    cancelled_invoice_id = _cancelled_invoice_id(db, issuance)
    if cancelled_invoice_id is not None and db.scalar(
        select(Invoice.id).where(Invoice.cancels_invoice_id == cancelled_invoice_id)
    ):
        return _completed_meanwhile(db, issuance)
    document = printed_document(issuance)
    # The day ARCA's rate is from (the last one with a rate before the issue date).
    # Pesos, and issuances from before the rate's day was kept: the issue date.
    rate_date = json.loads(issuance.request_json).get("rate_date") or document.issue_date.isoformat()
    key = _storage_key(issuance)
    pdf = _store_pdf(storage, key, render_invoice(document))
    now = naive(clock())
    stored_file = StoredFile(
        id=str(uuid.uuid4()), relative_path=key, sha256=sha256_hex(pdf), mime_type=PDF_TYPE, byte_size=len(pdf),
        created_at=now,
    )
    invoice = Invoice(
        id=str(uuid.uuid4()),
        status=ISSUED_STATUS,
        uploaded_at=now,
        locked_at=now,
        invoice_type=document.invoice_type,
        point_of_sale=f"{document.point_of_sale:05d}",
        invoice_number=number_text(document.point_of_sale, document.number),
        issue_date=document.issue_date.isoformat(),
        client_name=document.client_name,
        client_tax_id=document.client_id,
        currency=document.currency,
        total_original=document.total,
        total_ars=document.total_ars,
        fx_rate=document.rate,
        fx_date=rate_date,
        fx_source=FX_SOURCE,
        arca_environment=issuance.environment,
        document_kind=issuance.document_kind,
        cancels_invoice_id=cancelled_invoice_id,
        stored_file_id=stored_file.id,
    )
    try:
        db.add(stored_file)
        db.flush()
        db.add(invoice)
        db.flush()
    except IntegrityError:  # the same PDF, or the same cancelled invoice, got there first
        db.rollback()
        return _completed_meanwhile(db, issuance)
    claimed = db.execute(
        update(ArcaIssuance)
        .where(ArcaIssuance.id == issuance.id, ArcaIssuance.invoice_id.is_(None))
        .values(invoice_id=invoice.id)
        .execution_options(synchronize_session=False)
    ).rowcount == 1
    if not claimed:  # another request completed it first
        db.rollback()
    else:
        db.commit()
    db.refresh(issuance)
    return issuance


def _completed_meanwhile(db: Session, issuance: ArcaIssuance) -> ArcaIssuance:
    """Something took this document's place: another "Completar" of the same issuance, or another credit note."""
    db.refresh(issuance)
    if issuance.invoice_id is None:
        raise NotResolvable(
            "La factura que anula ya tiene otra nota de crédito cargada en Tevildo. "
            "Quitale ese vínculo y completá de nuevo."
        )
    return issuance


def _cancelled_invoice_id(db: Session, issuance: ArcaIssuance) -> str | None:
    """The invoice row a credit note cancels (None for an invoice). Locking the credit note is what cancels it."""
    if issuance.document_kind != CREDIT_NOTE:
        return None
    cancelled = db.get(ArcaIssuance, issuance.cancels_issuance_id)
    if cancelled.invoice_id is None:
        raise NotResolvable("Completá primero la factura que esta nota de crédito anula: le falta el PDF.")
    return cancelled.invoice_id


def _complete_quietly(db: Session, storage: Storage, issuance: ArcaIssuance, clock: Clock) -> None:
    """After a CAE, a failing PDF must not hide the authorization: it stays "falta el PDF"."""
    try:
        complete(db, storage, issuance.id, clock)
    except Exception:
        db.rollback()
        logger.exception("Issuance %s is authorized but its PDF or invoice could not be made", issuance.id)
    db.refresh(issuance)


# --- Reading an authorized invoice back -------------------------------------------

def _comparison(issuance: ArcaIssuance, found: FoundInvoice | None, cae: str | None) -> dict:
    """What ARCA has under that number against what was sent, difference by difference."""
    if found is None:
        return {"outcome": MISMATCH, "found": None, "differences": []}
    module = wsfex if issuance.invoice_type == "E" else wsfe
    sent = json.loads(issuance.request_json)["arca"]
    expected = module.expected(sent) | module.expected_identity(sent) | {"cae": cae or ""}
    actual = found.fields | found.identity | {"cae": found.cae or ""}
    differences = [
        {"field": name, "sent": value, "found": actual.get(name, "")}
        for name, value in expected.items() if actual.get(name, "") != value
    ]
    return {"outcome": MISMATCH if differences else VERIFIED, "found": found.raw, "differences": differences}


def _with_verification(result_json: str | None, record: dict, now: datetime) -> str:
    """Every read-back is kept, the newest last."""
    result = json.loads(result_json) if result_json else {}
    result.setdefault("verifications", []).append({"checked_at": naive(now).isoformat(), **record})
    return json.dumps(result, ensure_ascii=False, default=str)


def verification_of(issuance: ArcaIssuance) -> dict | None:
    """
    The read-back that stands for an authorized invoice, or None if ARCA was never asked.

    It is the last one ARCA answered: a later attempt that got no answer does
    not replace it (a difference stays flagged until ARCA shows the same
    invoice) and is reported apart, as `retry_failed_at`. With no answer at
    all, it is the last failed attempt.
    """
    if issuance.state != "authorized" or not issuance.arca_result_json:
        return None
    checks = json.loads(issuance.arca_result_json).get("verifications")
    if not checks:
        return None
    newest = checks[-1]
    answered = [check for check in checks if check["outcome"] != UNREADABLE]
    if not answered or answered[-1] is newest:
        return newest
    return {**answered[-1], "retry_failed_at": newest["checked_at"]}


def _read_back(db: Session, arca: Callable[[], ArcaSession], issuance: ArcaIssuance, clock: Clock) -> None:
    try:
        found = arca().find(issuance)
    except ArcaError as error:
        db.rollback()
        logger.warning("Issuance %s could not be read back from ARCA: %s", issuance.id, error)
        record = {"outcome": UNREADABLE, "error": str(error)}
    else:
        record = _comparison(issuance, found, issuance.cae)
    db.refresh(issuance, with_for_update=True)  # two read-backs at once must not lose one
    issuance.arca_result_json = _with_verification(issuance.arca_result_json, record, clock())
    db.commit()
    db.refresh(issuance)


def _read_back_quietly(db: Session, arca: ArcaSession, issuance: ArcaIssuance, clock: Clock) -> None:
    """Right after a CAE: whatever goes wrong here, the invoice is issued and stays so."""
    try:
        _read_back(db, lambda: arca, issuance, clock)
    except Exception:
        db.rollback()
        logger.exception("The read-back of issuance %s failed", issuance.id)
        db.refresh(issuance)


def verify(
    db: Session, transport: ArcaTransport, credentials: ArcaCredentials, issuance_id: str, clock: Clock = utc_now,
) -> ArcaIssuance:
    """Read an authorized invoice back from ARCA and note whether it is what was sent. Only reads."""
    issuance = db.get(ArcaIssuance, issuance_id)
    if issuance is None:
        raise NotFound("No existe esa emisión.")
    if issuance.state != "authorized":
        raise NotResolvable(f"Solo se verifica una {noun(issuance)} que ARCA autorizó.")
    environment = Environment(issuance.environment)
    refuse_production(environment)
    _read_back(
        db, lambda: ArcaSession(db, transport, credentials, environment, issuance.invoice_type), issuance, clock,
    )
    return issuance


# --- Resolving an unknown result ------------------------------------------------

def _resolution_json(issuance: ArcaIssuance, found: FoundInvoice | None, **facts) -> str:
    previous = json.loads(issuance.arca_result_json) if issuance.arca_result_json else {}
    previous.setdefault("resolutions", []).append({
        "found": found.raw if found else None,
        "found_fields": _shown(issuance, found) if found else None,
        **facts,
    })
    return json.dumps(previous, ensure_ascii=False, default=str)


def _must_match(issuance: ArcaIssuance) -> dict[str, str]:
    """
    What ARCA has to show under that number for it to be this issuance. For a
    credit note that includes the invoice it cancels: another one for the same
    client, amount and day would otherwise pass for it, and cancel the wrong invoice.
    """
    module = _MODULES[issuance.invoice_type]
    sent = json.loads(issuance.request_json)["arca"]
    fields = module.expected(sent)
    if issuance.document_kind == CREDIT_NOTE:
        fields["cancels"] = module.expected_identity(sent)["cancels"]
    return fields


def _shown(issuance: ArcaIssuance, found: FoundInvoice) -> dict[str, str]:
    """The same fields, as ARCA has them."""
    if issuance.document_kind == CREDIT_NOTE:
        return found.fields | {"cancels": found.identity.get("cancels", "")}
    return found.fields


def resolvable_at(issuance: ArcaIssuance) -> datetime:
    """From when ARCA can be asked about it (naive UTC): not while it may still be processing the request."""
    return (issuance.sent_at or issuance.created_at) + RESOLVE_WAIT


@dataclass(frozen=True)
class Conflict:
    """What the last check found, next to what Tevildo sent: the two a person has to compare."""
    asked_at: str  # naive UTC, ISO-8601
    last_number: int
    sent: dict[str, str]
    found: dict[str, str] | None  # None: ARCA used the number but doesn't have the invoice


def conflict_of(issuance: ArcaIssuance) -> Conflict | None:
    if issuance.state != "conflict":
        return None
    last_check = json.loads(issuance.arca_result_json)["resolutions"][-1]
    return Conflict(
        asked_at=last_check["asked_at"],
        last_number=last_check["last_number"],
        sent=_must_match(issuance),
        found=last_check["found_fields"],
    )


def resolve(
    db: Session, transport: ArcaTransport, credentials: ArcaCredentials, storage: Storage, issuance_id: str,
    clock: Clock = utc_now,
) -> ArcaIssuance:
    """Ask ARCA whether the invoice of an unresolved issuance exists. Only when the user asks."""
    issuance = db.get(ArcaIssuance, issuance_id)
    if issuance is None:
        raise NotFound("No existe esa emisión.")
    if issuance.state not in UNRESOLVED_STATES:
        raise NotResolvable("Esta emisión ya está resuelta.")
    environment = Environment(issuance.environment)
    refuse_production(environment)
    now = clock()
    if naive(now) < resolvable_at(issuance):
        raise NotResolvable("ARCA puede estar procesándola todavía. Esperá un par de minutos y consultá de nuevo.")

    if issuance.state == "pending" and issuance.sent_at is None:
        # Never sent. The sender sets sent_at with the same condition, so if it
        # got there first, this changes nothing and the row stays pending.
        _transition(
            db, issuance.id, ("pending",), ArcaIssuance.sent_at.is_(None), state="not_issued", resolved_at=naive(now),
            error_code="not_sent", error_message="La solicitud nunca se envió a ARCA.",
        )
        db.refresh(issuance)
        return issuance

    arca = ArcaSession(db, transport, credentials, environment, issuance.invoice_type)
    found = arca.find(issuance)
    last = arca.last_number(issuance.point_of_sale, issuance.document_kind)
    facts: dict[str, Any] = {"asked_at": naive(now).isoformat(), "last_number": last}
    if issuance.invoice_type == "E":
        facts["last_request_id"] = arca.ask(wsfex.last_request_id)  # information only: rejected Ids count too
    result_json = _resolution_json(issuance, found, **facts)

    if found is not None and _shown(issuance, found) == _must_match(issuance) and found.cae:
        # Finding it is also its read-back: the CAE is ARCA's own, the rest is compared
        _transition(
            db, issuance.id, UNRESOLVED_STATES, state="authorized", cae=found.cae,
            cae_due_date=found.cae_due_date.isoformat() if found.cae_due_date else None,
            arca_result_json=_with_verification(result_json, _comparison(issuance, found, found.cae), now),
            resolved_at=naive(now), error_code=None, error_message=None,
        )
        db.refresh(issuance)
        _complete_quietly(db, storage, issuance, clock)
    elif found is None and last < issuance.number:
        _transition(
            db, issuance.id, UNRESOLVED_STATES, state="not_issued", arca_result_json=result_json,
            resolved_at=naive(now), error_code="not_found",
            error_message=f"ARCA no tiene esta {noun(issuance)}: el número quedó libre.",
        )
    else:
        _transition(
            db, issuance.id, UNRESOLVED_STATES, state="conflict", arca_result_json=result_json,
            error_code="mismatch" if found else "number_used",
            error_message=(
                f"ARCA tiene una {noun(issuance)} con este número, pero no coincide con la que Tevildo envió."
                if found else f"ARCA ya usó este número, pero no encuentra la {noun(issuance)}."
            ),
        )
    db.refresh(issuance)
    return issuance


def dismiss(db: Session, issuance_id: str, note: str, clock: Clock = utc_now) -> ArcaIssuance:
    """A person decided the conflicting invoice isn't Tevildo's: frees the sequence, keeping why."""
    issuance = db.get(ArcaIssuance, issuance_id)
    if issuance is None:
        raise NotFound("No existe esa emisión.")
    if issuance.state != "conflict":
        raise NotResolvable("Solo se puede descartar una emisión en conflicto.")
    note = note.strip()
    if len(note) < MIN_NOTE_LENGTH:
        raise IssueRefused(f"Explicá por qué la descartás (al menos {MIN_NOTE_LENGTH} caracteres).")
    _transition(
        db, issuance.id, ("conflict",), state="not_issued", resolution_note=note, resolved_at=naive(clock()),
    )
    db.refresh(issuance)
    return issuance


def list_issuances(db: Session) -> list[ArcaIssuance]:
    """Unresolved first (they block a sequence), then the newest."""
    rows = list(db.scalars(select(ArcaIssuance).order_by(ArcaIssuance.created_at.desc())))
    return sorted(rows, key=lambda row: row.state not in UNRESOLVED_STATES)
