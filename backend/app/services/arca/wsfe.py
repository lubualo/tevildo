"""
Factura C (WSFEv1): the last number, authorizing one invoice, and finding one.

Rules from ARCA's manual (RG 4291, v4.8, 2026-12-01) that shape the request:
- Factura C: ImpNeto is the subtotal; ImpIVA, ImpTotConc and ImpOpEx are 0
  and there is no IVA array; ImpTotal = ImpNeto + ImpTrib (10044-10048).
- Concepto 2 (services) needs FchServDesde, FchServHasta and FchVtoPago
  (10049); FchServDesde <= FchServHasta (10032), FchVtoPago >= CbteFch (10036).
- Pesos only: MonId PES, MonCotiz 1, no CanMisMonExt (10241).
- CondicionIVAReceptorId is required (RG 5616, 10246).
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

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


def last_number(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str, point_of_sale: int, log: CallLog
) -> int:
    """Number of the last Factura C ARCA authorized at that punto de venta (0: none yet)."""
    result = call_operation(
        transport, environment, Service.WSFE, "FECompUltimoAutorizado", log,
        Auth=_auth(ticket, cuit),
        PtoVta=point_of_sale,
        CbteTipo=FACTURA_C,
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

    The request must be the one recorded before sending (build_request).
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


def find(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str,
    point_of_sale: int, number: int, log: CallLog,
) -> FoundInvoice | None:
    """The Factura C ARCA has with that number, or None. Raises ArcaError when ARCA can't say."""
    result = call_operation(
        transport, environment, Service.WSFE, "FECompConsultar", log,
        Auth=_auth(ticket, cuit),
        FeCompConsReq={"CbteTipo": FACTURA_C, "CbteNro": number, "PtoVta": point_of_sale},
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
    return FoundInvoice(
        fields=comparable(
            issue_date=arca_date(found.CbteFch), total=found.ImpTotal, currency=found.MonId,
            doc_type=found.DocTipo, doc_number=found.DocNro,
            service_from=arca_date(found.FchServDesde), service_to=arca_date(found.FchServHasta),
            result=found.Resultado,
        ),
        # The client is in the fields above: a Factura C names it by its document
        identity=comparable(invoice_type=found.CbteTipo, point_of_sale=found.PtoVta, number=found.CbteDesde),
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
    """Which invoice FECompConsultar must show for the request that was sent."""
    header, sent = request["FeCabReq"], request["FeDetReq"]["FECAEDetRequest"][0]
    return comparable(invoice_type=header["CbteTipo"], point_of_sale=header["PtoVta"], number=sent["CbteDesde"])
