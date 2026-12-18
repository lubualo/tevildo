"""Factura E, for exports (WSFEXv1)."""
from app.services.arca.errors import ArcaRejected, ArcaUnexpectedAnswer
from app.services.arca.soap import CallLog, call_operation
from app.services.arca.transport import ArcaTransport, Environment, Service
from app.services.arca.wsaa import AccessTicket

FACTURA_E = 19  # ARCA's "tipo de comprobante"
_NO_ERROR = 0  # WSFEXv1 always sends an error block; this code means "OK"
_OPERATION = "FEXGetLast_CMP"


def last_number(
    transport: ArcaTransport, environment: Environment, ticket: AccessTicket, cuit: str, point_of_sale: int, log: CallLog
) -> int:
    """Number of the last Factura E ARCA authorized at that punto de venta (0: none yet)."""
    result = call_operation(
        transport, environment, Service.WSFEX, _OPERATION, log,
        # Unlike WSFEv1, the punto de venta and the type go inside Auth
        Auth={
            "Token": ticket.token, "Sign": ticket.sign, "Cuit": int(cuit),
            "Pto_venta": point_of_sale, "Cbte_Tipo": FACTURA_E,
        },
    )
    if result.FEXErr and result.FEXErr.ErrCode != _NO_ERROR:
        raise ArcaRejected(str(result.FEXErr.ErrCode), (result.FEXErr.ErrMsg or "").strip())
    if result.FEXResult_LastCMP is None:
        raise ArcaUnexpectedAnswer(_OPERATION)
    return result.FEXResult_LastCMP.Cbte_nro
