"""
Factura E, for exports (WSFEXv1): last number and request Id, the exchange
rate, authorizing one invoice, and finding one.

Rules from ARCA's manual (WSFEXv1 v3.1.1, 2025-08-18) that shape the request:
- Services (Tipo_expo 2): Permiso_existente empty but present (without the
  tag ARCA answers 1550: checked in homologación, 2026-12-31), no Incoterms;
  Fecha_pago is required (1672) and on or after Fecha_cbte (1674).
- The rate of a service invoice in a foreign currency must be BNA's selling
  rate of the business day before the invoice date (2053). CanMisMonExt "S"
  (paid in the same foreign currency) then requires that exact rate too.
- Every request has an Id; resending the same Id returns the first answer
  (Reproceso "S") instead of authorizing twice. Tevildo never resends: the Id
  is FEXGetLast_ID + 1, recorded before sending, and never reused.
- Not found: FEXGetCMP answers error 1020; FEXGetPARAM_Ctz answers 1800 for a
  day without a rate (checked in homologación, 2026-12-20).

A nota de crédito E (type 21) for services, same manual:
- It names exactly one Factura E, electronic and known to ARCA (Cmps_asoc:
  2043, 2047, 2048), with the issuer's own CUIT (2031), for services too
  (2049), to the same country (2050), in the same currency (2051), and is
  dated on or after it (2052).
- It carries the invoice's own exchange rate, whatever the day (2053).
- No CanMisMonExt (1605) and no Fecha_pago (1673). Forma_pago is required
  only for a Factura E (1620), so it is left out (user, 2026-12-31).
  Permiso_existente stays empty (1550).
- Credit notes are numbered apart from invoices (1535 checks the sequence of
  the type), and share the request Ids with them.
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

FACTURA_E = 19  # ARCA's "tipo de comprobante"
NOTA_CREDITO_E = 21
VOUCHER_TYPES = {INVOICE: FACTURA_E, CREDIT_NOTE: NOTA_CREDITO_E}
SERVICES = 2  # Tipo_expo
DOLLAR = "DOL"
UNITS = 7  # Pro_umed "unidades" (FEXGetPARAM_UMed)
SAME_CURRENCY = "S"  # CanMisMonExt: paid in the invoice's foreign currency (decided 2026-12-20)
PAYMENT_METHOD = "Transferencia bancaria"
_NO_ERROR = 0  # WSFEXv1 always sends an error block; this code means "OK"
TICKET_REFUSED = "1000"
NOT_FOUND = "1020"  # "Comprobante inexistente"
NO_RATE = "1800"  # "Codigo de moneda inexistente o SIN cotización" (that day)
# The client is identified by Id_impositivo; Cuit_pais_cliente is then optional
# for ARCA (1580) but required by the WSDL, and ARCA's .NET service reads a
# missing number as 0 anyway.
NO_COUNTRY_CUIT = 0
NO_EXPORT_PERMIT = ""  # Permiso_existente: services have none, and ARCA still wants the tag (1550)


@dataclass(frozen=True)
class FacturaE:
    """What a Factura E for services says. The total is in dollars, with cents."""
    request_id: int
    point_of_sale: int
    number: int
    issue_date: date
    total: Decimal
    rate: Decimal  # pesos per dollar, exactly as ARCA gave it
    country: int
    client_name: str
    client_address: str
    client_tax_id: str
    language: int
    description: str
    payment_date: date
    commercial_notes: str  # the service period, printed and sent as Obs_comerciales


@dataclass(frozen=True)
class NotaCreditoE:
    """A credit note that cancels one Factura E in full."""
    request_id: int
    point_of_sale: int
    number: int
    issue_date: date
    issuer_cuit: str
    invoice: dict  # the Cmp of the Factura E it cancels, exactly as it was sent


def _auth(ticket: AccessTicket, cuit: str, **extra) -> dict:
    return {"Token": ticket.token, "Sign": ticket.sign, "Cuit": int(cuit), **extra}


def _error(result) -> ArcaMessage | None:
    if result.FEXErr is None or result.FEXErr.ErrCode == _NO_ERROR:
        return None
    return ArcaMessage(str(result.FEXErr.ErrCode), (result.FEXErr.ErrMsg or "").strip())


def _checked(result, operation: str):
    """The result block, or ArcaRejected with ARCA's error."""
    error = _error(result)
    if error:
        raise ArcaRejected(error.code, error.message)
    if result.FEXResultGet is None:
        raise ArcaUnexpectedAnswer(operation)
    return result.FEXResultGet


def rate_text(rate: Decimal) -> str:
    """A rate as ARCA takes it: plain notation, the value unchanged."""
    return f"{rate:f}"


def build_request(invoice: FacturaE) -> dict:
    """The Cmp of FEXAuthorize, exactly as sent (money as strings, so JSON keeps it exact)."""
    total = f"{invoice.total:.2f}"
    return {
        "Id": invoice.request_id,
        "Fecha_cbte": to_arca_date(invoice.issue_date),
        "Cbte_Tipo": FACTURA_E,
        "Punto_vta": invoice.point_of_sale,
        "Cbte_nro": invoice.number,
        "Tipo_expo": SERVICES,
        "Permiso_existente": NO_EXPORT_PERMIT,
        "Dst_cmp": invoice.country,
        "Cliente": invoice.client_name,
        "Cuit_pais_cliente": NO_COUNTRY_CUIT,
        "Domicilio_cliente": invoice.client_address,
        "Id_impositivo": invoice.client_tax_id,
        "Moneda_Id": DOLLAR,
        "Moneda_ctz": rate_text(invoice.rate),
        "CanMisMonExt": SAME_CURRENCY,
        "Obs_comerciales": invoice.commercial_notes,
        "Imp_total": total,
        "Forma_pago": PAYMENT_METHOD,
        "Idioma_cbte": invoice.language,
        "Items": {"Item": [{
            "Pro_ds": invoice.description,
            "Pro_qty": "1",
            "Pro_umed": UNITS,
            "Pro_precio_uni": total,
            "Pro_bonificacion": "0",
            "Pro_total_item": total,
        }]},
        "Fecha_pago": to_arca_date(invoice.payment_date),
    }


def build_credit_note(note: NotaCreditoE) -> dict:
    """
    The Cmp of FEXAuthorize for a credit note, exactly as sent.

    Who, what and how much are copied from the invoice's own request, so they
    can't differ from what ARCA authorized: the client and its country, the
    currency, the rate, the total and the item.
    """
    invoice = note.invoice
    return {
        "Id": note.request_id,
        "Fecha_cbte": to_arca_date(note.issue_date),
        "Cbte_Tipo": NOTA_CREDITO_E,
        "Punto_vta": note.point_of_sale,
        "Cbte_nro": note.number,
        "Tipo_expo": SERVICES,
        "Permiso_existente": NO_EXPORT_PERMIT,
        "Dst_cmp": invoice["Dst_cmp"],
        "Cliente": invoice["Cliente"],
        "Cuit_pais_cliente": invoice["Cuit_pais_cliente"],
        "Domicilio_cliente": invoice["Domicilio_cliente"],
        "Id_impositivo": invoice["Id_impositivo"],
        "Moneda_Id": invoice["Moneda_Id"],
        "Moneda_ctz": invoice["Moneda_ctz"],
        "Obs_comerciales": invoice["Obs_comerciales"],
        "Imp_total": invoice["Imp_total"],
        "Cmps_asoc": {"Cmp_asoc": [{
            "Cbte_tipo": invoice["Cbte_Tipo"],
            "Cbte_punto_vta": invoice["Punto_vta"],
            "Cbte_nro": invoice["Cbte_nro"],
            "Cbte_cuit": int(note.issuer_cuit),
        }]},
        "Idioma_cbte": invoice["Idioma_cbte"],
        "Items": invoice["Items"],
    }


def last_number(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str, point_of_sale: int,
    log: CallLog, voucher_type: int = FACTURA_E,
) -> int:
    """Number of the last voucher of that type ARCA authorized at that punto de venta (0: none yet)."""
    operation = "FEXGetLast_CMP"
    result = call_operation(
        transport, environment, Service.WSFEX, operation, log,
        # Unlike WSFEv1, the punto de venta and the type go inside Auth
        Auth=_auth(ticket, cuit, Pto_venta=point_of_sale, Cbte_Tipo=voucher_type),
    )
    error = _error(result)
    if error:
        raise ArcaRejected(error.code, error.message)
    if result.FEXResult_LastCMP is None:
        raise ArcaUnexpectedAnswer(operation)
    return result.FEXResult_LastCMP.Cbte_nro


def last_request_id(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str, log: CallLog
) -> int:
    """The highest request Id ARCA has received from this CUIT (0: none yet)."""
    operation = "FEXGetLast_ID"
    result = call_operation(transport, environment, Service.WSFEX, operation, log, Auth=_auth(ticket, cuit))
    return _checked(result, operation).Id


def exchange_rate(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str, on: date, log: CallLog
) -> Decimal | None:
    """ARCA's dollar rate of that day, or None when it has none (a weekend or a holiday)."""
    operation = "FEXGetPARAM_Ctz"
    result = call_operation(
        transport, environment, Service.WSFEX, operation, log,
        Auth=_auth(ticket, cuit), Mon_id=DOLLAR, FchCotiz=on.isoformat(),
    )
    error = _error(result)
    if error and error.code == NO_RATE:
        return None
    found = _checked(result, operation)
    if arca_date(found.Mon_fecha) != on or found.Mon_ctz is None:
        raise ArcaUnexpectedAnswer(operation)
    return Decimal(str(found.Mon_ctz))


def authorize(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str, request: dict, log: CallLog
) -> AuthorizeAnswer:
    """
    Send FEXAuthorize once. Never raises for ARCA's answer: an unclear one is UNKNOWN.

    The request must be the one recorded before sending (build_request or build_credit_note).
    """
    refuse_production(environment)
    try:
        result = call_operation(
            transport, environment, Service.WSFEX, "FEXAuthorize", log,
            read_timeout=ISSUE_READ_TIMEOUT_SECONDS, Auth=_auth(ticket, cuit), Cmp=request,
        )
    except ArcaError as error:
        return unknown_from(error)
    return judge_answer(result, request)


def judge_answer(result, request: dict) -> AuthorizeAnswer:
    raw = as_data(result)
    error = _error(result)
    errors = (error,) if error else ()
    answer = result.FEXResultAuth
    observations = (
        (ArcaMessage(str(answer.Motivos_Obs).strip(), "Observación de ARCA"),)
        if answer is not None and answer.Motivos_Obs and str(answer.Motivos_Obs).strip() else ()
    )
    if error and error.code in INTERNAL_ERROR_CODES:
        return AuthorizeAnswer(Verdict.UNKNOWN, errors=errors, observations=observations, raw=raw)
    if error and (answer is None or answer.Resultado != APPROVED):
        return AuthorizeAnswer(
            Verdict.REJECTED, errors=errors, observations=observations, raw=raw,
            ticket_refused=error.code == TICKET_REFUSED,
        )
    if answer is None or answer.Id != request["Id"] or answer.Cbte_nro != request["Cbte_nro"]:
        return AuthorizeAnswer(Verdict.UNKNOWN, errors=errors, observations=observations, raw=raw)
    if answer.Resultado == APPROVED and answer.Cae:
        return AuthorizeAnswer(
            Verdict.AUTHORIZED, cae=str(answer.Cae).strip(), cae_due_date=arca_date(answer.Fch_venc_Cae),
            observations=observations, errors=errors, raw=raw,
        )
    if answer.Resultado == REJECTED:
        return AuthorizeAnswer(Verdict.REJECTED, errors=errors, observations=observations, raw=raw)
    return AuthorizeAnswer(Verdict.UNKNOWN, errors=errors, observations=observations, raw=raw)


def _associated(vouchers) -> str:
    """The vouchers a credit note names, as one comparable text: "19-4-1"."""
    return ", ".join(
        f"{voucher['Cbte_tipo']}-{voucher['Cbte_punto_vta']}-{voucher['Cbte_nro']}" for voucher in vouchers or []
    )


def find(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str,
    point_of_sale: int, number: int, log: CallLog, voucher_type: int = FACTURA_E,
) -> FoundInvoice | None:
    """The voucher of that type ARCA has with that number, or None. Raises ArcaError when ARCA can't say."""
    operation = "FEXGetCMP"
    result = call_operation(
        transport, environment, Service.WSFEX, operation, log,
        Auth=_auth(ticket, cuit), Cmp={"Cbte_tipo": voucher_type, "Punto_vta": point_of_sale, "Cbte_nro": number},
    )
    error = _error(result)
    # Checked first: with 1020, ARCA still sends a result block, filled with zeros
    if error and error.code == NOT_FOUND:
        return None
    found = _checked(result, operation)
    associated = as_data(found.Cmps_asoc).get("Cmp_asoc") if found.Cmps_asoc is not None else None
    return FoundInvoice(
        fields=comparable(
            request_id=found.Id, issue_date=arca_date(found.Fecha_cbte), total=found.Imp_total,
            currency=found.Moneda_Id, rate=found.Moneda_ctz, result=found.Resultado,
        ),
        identity=comparable(
            invoice_type=found.Cbte_tipo, point_of_sale=found.Punto_vta, number=found.Cbte_nro,
            client_name=found.Cliente, client_tax_id=found.Id_impositivo, country=found.Dst_cmp,
            cancels=_associated(associated),
        ),
        cae=str(found.Cae).strip() if found.Cae else None,
        cae_due_date=arca_date(found.Fch_venc_Cae),
        raw=as_data(found),
    )


def expected(request: dict) -> dict[str, str]:
    """What FEXGetCMP must show for the request that was sent."""
    return comparable(
        request_id=request["Id"], issue_date=arca_date(request["Fecha_cbte"]), total=Decimal(request["Imp_total"]),
        currency=request["Moneda_Id"], rate=Decimal(request["Moneda_ctz"]), result=APPROVED,
    )


def expected_identity(request: dict) -> dict[str, str]:
    """Which voucher FEXGetCMP must show, whose, and for a credit note which invoice it cancels."""
    return comparable(
        invoice_type=request["Cbte_Tipo"], point_of_sale=request["Punto_vta"], number=request["Cbte_nro"],
        client_name=request["Cliente"], client_tax_id=request["Id_impositivo"], country=request["Dst_cmp"],
        cancels=_associated(request.get("Cmps_asoc", {}).get("Cmp_asoc")),
    )
