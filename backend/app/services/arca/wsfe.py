"""Factura C (WSFEv1)."""
from app.services.arca.errors import ArcaRejected
from app.services.arca.soap import CallLog, call_operation
from app.services.arca.transport import ArcaTransport, Environment, Service
from app.services.arca.wsaa import AccessTicket

FACTURA_C = 11  # ARCA's "tipo de comprobante"


def last_number(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str, point_of_sale: int, log: CallLog
) -> int:
    """Number of the last Factura C ARCA authorized at that punto de venta (0: none yet)."""
    result = call_operation(
        transport, environment, Service.WSFE, "FECompUltimoAutorizado", log,
        Auth={"Token": ticket.token, "Sign": ticket.sign, "Cuit": int(cuit)},
        PtoVta=point_of_sale,
        CbteTipo=FACTURA_C,
    )
    errors = [error for error in (result.Errors.Err if result.Errors else []) if error is not None]
    if errors:
        raise ArcaRejected(str(errors[0].Code), (errors[0].Msg or "").strip())
    return result.CbteNro
