"""
Factura C (WSFEv1): the last number, authorizing one invoice, and finding one.

Rules from ARCA's manual (RG 4291, v4.8, 2026-12-01) that shape the request:
- Factura C: ImpNeto is the subtotal; ImpIVA, ImpTotConc and ImpOpEx are 0
  and there is no IVA array; ImpTotal = ImpNeto + ImpTrib (10044-10048).
- Concepto 2 (services) needs FchServDesde, FchServHasta and FchVtoPago
  (10049); FchServDesde <= FchServHasta (10032), FchVtoPago >= CbteFch (10036).
- Pesos only: MonId PES, MonCotiz 1, no CanMisMonExt (10241).
- CondicionIVAReceptorId is required (RG 5616, 10246).

A nota de crédito C (type 13), same manual:
- It must name the voucher it adjusts (CbtesAsoc, 10197); for 13 that can be
  an 11, 12, 13 or 15 (10040). ARCA checks that it exists (10041) and that
  the credit note isn't for more than it (10237), both as observations.
- Dated N-10 to N+10 and not before the last credit note C of the punto de
  venta (10016); an invoice dated after its credit note must be of the same
  month (10210), which Tevildo never sends: the credit note is never dated
  before its invoice.
- Services still need FchServDesde, FchServHasta and FchVtoPago (10049), and
  FchVtoPago can't be before the credit note's date (10036): the invoice's
  own due date may be, so the credit note's date is sent.
- Credit notes are numbered apart from invoices.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.models.invoice import CREDIT_NOTE, INVOICE
from app.services.arca.authorization import (
    APPROVED,
    INTERNAL_ERROR_CODES,
    ISSUE_READ_TIMEOUT_SECONDS,
    REJECTED,
    ArcaMessage,
    AuthorizeAnswer,
    FoundInvoice,
    Verdict,
    arca_date,
    as_data,
    comparable,
    to_arca_date,
    unknown_from,
)
from app.services.arca.environment import refuse_production
from app.services.arca.errors import ArcaError, ArcaRejected, ArcaUnexpectedAnswer
from app.services.arca.soap import CallLog, call_operation
from app.services.arca.transport import ArcaTransport, Environment, Service
from app.services.arca.wsaa import AccessTicket

FACTURA_C = 11  # ARCA's "tipo de comprobante"
NOTA_CREDITO_C = 13
VOUCHER_TYPES = {INVOICE: FACTURA_C, CREDIT_NOTE: NOTA_CREDITO_C}
SERVICES = 2  # Concepto
PESOS = "PES"
TICKET_REFUSED = "600"
NOT_FOUND = "602"  # "No existen datos en nuestros registros"


@dataclass(frozen=True)
class FacturaC:
    """What a Factura C says. Amounts in pesos, with cents."""
    point_of_sale: int
    number: int
    issue_date: date
    total: Decimal
    doc_type: int
    doc_number: int  # 0 for a consumidor final without a document
    iva_condition: int
    service_from: date
    service_to: date
    payment_due: date


@dataclass(frozen=True)
class NotaCreditoC:
    """A credit note that cancels one Factura C in full."""
    point_of_sale: int
    number: int
    issue_date: date
    issuer_cuit: str
    invoice: dict  # the FeCAEReq of the Factura C it cancels, exactly as it was sent


def _auth(ticket: AccessTicket, cuit: str) -> dict:
    return {"Token": ticket.token, "Sign": ticket.sign, "Cuit": int(cuit)}


def _messages(block, item_name: str) -> tuple[ArcaMessage, ...]:
    items = getattr(block, item_name, None) if block else None
    return tuple(ArcaMessage(str(item.Code), (item.Msg or "").strip()) for item in items or [] if item is not None)


def build_request(invoice: FacturaC) -> dict:
    """The FeCAEReq of FECAESolicitar, exactly as sent (money as strings, so JSON keeps it exact)."""
    total = f"{invoice.total:.2f}"
    return {
        "FeCabReq": {"CantReg": 1, "PtoVta": invoice.point_of_sale, "CbteTipo": FACTURA_C},
        "FeDetReq": {"FECAEDetRequest": [{
            "Concepto": SERVICES,
            "DocTipo": invoice.doc_type,
            "DocNro": invoice.doc_number,
            "CbteDesde": invoice.number,
            "CbteHasta": invoice.number,
            "CbteFch": to_arca_date(invoice.issue_date),
            "ImpTotal": total,
            "ImpTotConc": "0.00",
            "ImpNeto": total,
            "ImpOpEx": "0.00",
            "ImpTrib": "0.00",
            "ImpIVA": "0.00",
            "FchServDesde": to_arca_date(invoice.service_from),
            "FchServHasta": to_arca_date(invoice.service_to),
            "FchVtoPago": to_arca_date(invoice.payment_due),
            "MonId": PESOS,
            "MonCotiz": "1",
            "CondicionIVAReceptorId": invoice.iva_condition,
        }]},
    }


def build_credit_note(note: NotaCreditoC) -> dict:
    """
    The FeCAEReq of FECAESolicitar for a credit note, exactly as sent.

    Who, what and how much are copied from the invoice's own request, so they
    can't differ from what ARCA authorized: the receiver, the amounts and the
    service period.
    """
    header, invoice = note.invoice["FeCabReq"], note.invoice["FeDetReq"]["FECAEDetRequest"][0]
    copied = (
        "Concepto", "DocTipo", "DocNro", "ImpTotal", "ImpTotConc", "ImpNeto", "ImpOpEx", "ImpTrib", "ImpIVA",
        "FchServDesde", "FchServHasta", "MonId", "MonCotiz", "CondicionIVAReceptorId",
    )
    issue_date = to_arca_date(note.issue_date)
    return {
        "FeCabReq": {"CantReg": 1, "PtoVta": note.point_of_sale, "CbteTipo": NOTA_CREDITO_C},
        "FeDetReq": {"FECAEDetRequest": [{
            **{name: invoice[name] for name in copied},
            "CbteDesde": note.number,
            "CbteHasta": note.number,
            "CbteFch": issue_date,
            "FchVtoPago": issue_date,
            "CbtesAsoc": {"CbteAsoc": [{
                "Tipo": header["CbteTipo"],
                "PtoVta": header["PtoVta"],
                "Nro": invoice["CbteDesde"],
                "Cuit": note.issuer_cuit,
                "CbteFch": invoice["CbteFch"],
            }]},
        }]},
    }


def last_number(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str, point_of_sale: int,
    log: CallLog, voucher_type: int = FACTURA_C,
) -> int:
    """Number of the last voucher of that type ARCA authorized at that punto de venta (0: none yet)."""
    result = call_operation(
        transport, environment, Service.WSFE, "FECompUltimoAutorizado", log,
        Auth=_auth(ticket, cuit),
        PtoVta=point_of_sale,
        CbteTipo=voucher_type,
    )
    errors = _messages(result.Errors, "Err")
    if errors:
        raise ArcaRejected(errors[0].code, errors[0].message)
    return result.CbteNro


def authorize(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str, request: dict, log: CallLog
) -> AuthorizeAnswer:
    """
    Send FECAESolicitar once. Never raises for ARCA's answer: an unclear one is UNKNOWN.

    The request must be the one recorded before sending (build_request or build_credit_note).
    """
    refuse_production(environment)
    try:
        result = call_operation(
            transport, environment, Service.WSFE, "FECAESolicitar", log,
            read_timeout=ISSUE_READ_TIMEOUT_SECONDS, Auth=_auth(ticket, cuit), FeCAEReq=request,
        )
    except ArcaError as error:
        return unknown_from(error)
    return judge_answer(result, request)


def judge_answer(result, request: dict) -> AuthorizeAnswer:
    raw = as_data(result)
    errors = _messages(result.Errors, "Err")
    details = (result.FeDetResp.FECAEDetResponse if result.FeDetResp else None) or []
    detail = details[0] if len(details) == 1 else None
    observations = _messages(detail.Observaciones, "Obs") if detail else ()
    if any(error.code in INTERNAL_ERROR_CODES for error in errors):
        return AuthorizeAnswer(Verdict.UNKNOWN, errors=errors, observations=observations, raw=raw)
    sent = request["FeDetReq"]["FECAEDetRequest"][0]
    if detail is None or detail.CbteDesde != sent["CbteDesde"]:
        if errors and not details:  # refused as a whole, before looking at the invoice
            return AuthorizeAnswer(
                Verdict.REJECTED, errors=errors, raw=raw, ticket_refused=errors[0].code == TICKET_REFUSED
            )
        return AuthorizeAnswer(Verdict.UNKNOWN, errors=errors, raw=raw)
    if detail.Resultado == APPROVED and detail.CAE:
        return AuthorizeAnswer(
            Verdict.AUTHORIZED, cae=str(detail.CAE), cae_due_date=arca_date(detail.CAEFchVto),
            observations=observations, errors=errors, raw=raw,
        )
    if detail.Resultado == REJECTED:
        return AuthorizeAnswer(Verdict.REJECTED, errors=errors, observations=observations, raw=raw)
    return AuthorizeAnswer(Verdict.UNKNOWN, errors=errors, observations=observations, raw=raw)


def _associated(vouchers) -> str:
    """The vouchers a credit note names, as one comparable text: "11-3-1"."""
    return ", ".join(f"{voucher['Tipo']}-{voucher['PtoVta']}-{voucher['Nro']}" for voucher in vouchers or [])


def find(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str,
    point_of_sale: int, number: int, log: CallLog, voucher_type: int = FACTURA_C,
) -> FoundInvoice | None:
    """The voucher of that type ARCA has with that number, or None. Raises ArcaError when ARCA can't say."""
    result = call_operation(
        transport, environment, Service.WSFE, "FECompConsultar", log,
        Auth=_auth(ticket, cuit),
        FeCompConsReq={"CbteTipo": voucher_type, "CbteNro": number, "PtoVta": point_of_sale},
    )
    errors = _messages(result.Errors, "Err")
    if any(error.code == NOT_FOUND for error in errors):
        return None
    if errors:
        raise ArcaRejected(errors[0].code, errors[0].message)
    found = result.ResultGet
    if found is None:
        raise ArcaUnexpectedAnswer("FECompConsultar")
    due = arca_date(found.FchVto)
    associated = as_data(found.CbtesAsoc).get("CbteAsoc") if found.CbtesAsoc is not None else None
    return FoundInvoice(
        fields=comparable(
            issue_date=arca_date(found.CbteFch), total=found.ImpTotal, currency=found.MonId,
            doc_type=found.DocTipo, doc_number=found.DocNro,
            service_from=arca_date(found.FchServDesde), service_to=arca_date(found.FchServHasta),
            result=found.Resultado,
        ),
        # The client is in the fields above: a Factura C names it by its document
        identity=comparable(
            invoice_type=found.CbteTipo, point_of_sale=found.PtoVta, number=found.CbteDesde,
            cancels=_associated(associated),
        ),
        cae=str(found.CodAutorizacion) if found.CodAutorizacion else None,
        cae_due_date=due,
        raw=as_data(found),
    )


def expected(request: dict) -> dict[str, str]:
    """What FECompConsultar must show for the request that was sent."""
    sent = request["FeDetReq"]["FECAEDetRequest"][0]
    return comparable(
        issue_date=arca_date(sent["CbteFch"]), total=Decimal(sent["ImpTotal"]), currency=sent["MonId"],
        doc_type=sent["DocTipo"], doc_number=sent["DocNro"],
        service_from=arca_date(sent["FchServDesde"]), service_to=arca_date(sent["FchServHasta"]),
        result=APPROVED,
    )


def expected_identity(request: dict) -> dict[str, str]:
    """Which voucher FECompConsultar must show, and for a credit note which invoice it cancels."""
    header, sent = request["FeCabReq"], request["FeDetReq"]["FECAEDetRequest"][0]
    return comparable(
        invoice_type=header["CbteTipo"], point_of_sale=header["PtoVta"], number=sent["CbteDesde"],
        cancels=_associated(sent.get("CbtesAsoc", {}).get("CbteAsoc")),
    )
