"""A pretend ARCA and throwaway certificates for the tests. No network."""
import base64
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from xml.sax.saxutils import escape

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from app.services.arca.credentials import ArcaCredentials
from app.services.arca.transport import ENDPOINTS, ArcaTransport, Environment, Service

CUIT = "20123456786"  # made up, with a valid check digit
HOMO = Environment.HOMOLOGACION
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

TOKEN, SIGN = "SECRET-TOKEN", "SECRET-SIGN"


def make_certificate(key=KEY, cuit: str = CUIT, days: int = 365, public_key=None) -> x509.Certificate:
    """Signed by itself, with the subject WSASS gives: the CUIT and the alias."""
    name = x509.Name([
        x509.NameAttribute(NameOID.SERIAL_NUMBER, f"CUIT {cuit}"),
        x509.NameAttribute(NameOID.COMMON_NAME, "tevildo-test"),
    ])
    now = datetime.now(timezone.utc)
    return (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(public_key or key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=730)).not_valid_after(now + timedelta(days=days))
        .sign(key, hashes.SHA256())
    )


def pem(certificate: x509.Certificate) -> str:
    return certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")


def cert_b64(certificate: x509.Certificate) -> str:
    return base64.b64encode(pem(certificate).encode("ascii")).decode("ascii")


def key_b64(key=KEY) -> str:
    return base64.b64encode(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )).decode("ascii")


def make_credentials(**certificate) -> ArcaCredentials:
    return ArcaCredentials(cuit=CUIT, certificate=make_certificate(**certificate), private_key=KEY)


def soap(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
        f"<soap:Header/><soap:Body>{body}</soap:Body></soap:Envelope>"
    )


def ticket_answer(hours: float = 12, token: str = TOKEN, age: timedelta = timedelta()) -> tuple[int, str]:
    now = datetime.now(timezone(timedelta(hours=-3))) - age
    ticket = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><loginTicketResponse version="1.0"><header>'
        f"<generationTime>{now.isoformat()}</generationTime>"
        f"<expirationTime>{(now + timedelta(hours=hours)).isoformat()}</expirationTime></header>"
        f"<credentials><token>{token}</token><sign>{SIGN}</sign></credentials></loginTicketResponse>"
    )
    return 200, soap(
        '<loginCmsResponse xmlns="http://wsaa.view.sua.dvadac.desein.afip.gov">'
        f"<loginCmsReturn>{escape(ticket)}</loginCmsReturn></loginCmsResponse>"
    )


def fault_answer(code: str, message: str) -> tuple[int, str]:
    """As WSAA refuses (recorded from homologación, 2026-12-18)."""
    return 500, soap(
        f'<soap:Fault><faultcode xmlns:ns1="http://xml.apache.org/axis/">ns1:{code}</faultcode>'
        f"<faultstring>{message}</faultstring></soap:Fault>"
    )


def wsfe_answer(number: int = 0, error: tuple[int, str] | None = None) -> tuple[int, str]:
    errors = f"<Errors><Err><Code>{error[0]}</Code><Msg>{error[1]}</Msg></Err></Errors>" if error else ""
    return 200, soap(
        '<FECompUltimoAutorizadoResponse xmlns="http://ar.gov.afip.dif.FEV1/"><FECompUltimoAutorizadoResult>'
        f"<PtoVta>2</PtoVta><CbteTipo>11</CbteTipo><CbteNro>{number}</CbteNro>{errors}"
        "</FECompUltimoAutorizadoResult></FECompUltimoAutorizadoResponse>"
    )


def wsfex_answer(number: int = 0, error: tuple[int, str] | None = None) -> tuple[int, str]:
    last = "" if error else f"<FEXResult_LastCMP><Cbte_nro>{number}</Cbte_nro><Cbte_fecha/></FEXResult_LastCMP>"
    code, message = error or (0, "OK")
    return 200, soap(
        '<FEXGetLast_CMPResponse xmlns="http://ar.gov.afip.dif.fexv1/"><FEXGetLast_CMPResult>'
        f"{last}<FEXErr><ErrCode>{code}</ErrCode><ErrMsg>{message}</ErrMsg></FEXErr>"
        "</FEXGetLast_CMPResult></FEXGetLast_CMPResponse>"
    )


class FakeArca:
    """
    Answers each service with (status, body), an exception, or a function returning either.
    An answer in `operations` (by operation name, e.g. "FEXAuthorize") wins over the service's.
    """

    def __init__(self) -> None:
        self.answers = {Service.WSAA: ticket_answer(), Service.WSFE: wsfe_answer(7), Service.WSFEX: wsfex_answer(12)}
        self.operations: dict[str, object] = {}
        self.sent: list[SimpleNamespace] = []
        self._services = {url: service for (environment, service), url in ENDPOINTS.items() if environment is HOMO}

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None

    def request(self, method, url, data, headers, timeout, allow_redirects):
        service = self._services[url]  # production addresses aren't here: calling one fails
        operation = headers.get("SOAPAction", "").strip('"').rsplit("/", 1)[-1] or None
        self.sent.append(SimpleNamespace(
            service=service, operation=operation, body=data.decode("utf-8"), headers=headers, timeout=timeout,
        ))
        answer = self.operations.get(operation, self.answers[service])
        if callable(answer):
            answer = answer()
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        return SimpleNamespace(status_code=status, content=body.encode("utf-8"))

    def transport(self) -> ArcaTransport:
        return ArcaTransport(lambda: self)

    def calls(self, service: Service) -> list[SimpleNamespace]:
        return [sent for sent in self.sent if sent.service is service]

    def called(self, operation: str) -> list[SimpleNamespace]:
        return [sent for sent in self.sent if sent.operation == operation]


# --- Issuing (as ARCA's manuals describe the answers; WSFEv1 v4.8, WSFEXv1 v3.1.1) ---

CAE = "76123456789012"
CAE_DUE = "20261228"
_FEV1 = "http://ar.gov.afip.dif.FEV1/"
_FEX = "http://ar.gov.afip.dif.fexv1/"


def _fex(operation: str, result: str, error: tuple[int, str] = (0, "OK")) -> tuple[int, str]:
    return 200, soap(
        f'<{operation}Response xmlns="{_FEX}"><{operation}Result>{result}'
        f"<FEXErr><ErrCode>{error[0]}</ErrCode><ErrMsg>{error[1]}</ErrMsg></FEXErr>"
        f"</{operation}Result></{operation}Response>"
    )


def fex_last_id_answer(last_id: int) -> tuple[int, str]:
    return _fex("FEXGetLast_ID", f"<FEXResultGet><Id>{last_id}</Id></FEXResultGet>")


def fex_rate_answer(rate: str | None, on: str = "20261217") -> tuple[int, str]:
    """A rate for that day; None: no rate that day (error 1800, as homologación answers a Sunday)."""
    if rate is None:
        return _fex("FEXGetPARAM_Ctz", "", (1800, "Codigo  de moneda (DOL) inexistente o SIN cotización"))
    return _fex("FEXGetPARAM_Ctz", f"<FEXResultGet><Mon_ctz>{rate}</Mon_ctz><Mon_fecha>{on}</Mon_fecha></FEXResultGet>")


def fex_authorize_answer(
    request_id: int, number: int, result: str = "A", cae: str = CAE, error: tuple[int, str] = (0, "OK"),
    observations: str = "", point_of_sale: int = 4,
) -> tuple[int, str]:
    auth = (
        f"<FEXResultAuth><Id>{request_id}</Id><Cuit>{CUIT}</Cuit><Cbte_tipo>19</Cbte_tipo>"
        f"<Punto_vta>{point_of_sale}</Punto_vta><Cbte_nro>{number}</Cbte_nro>"
        f"<Cae>{cae if result == 'A' else ''}</Cae><Fch_venc_Cae>{CAE_DUE if result == 'A' else ''}</Fch_venc_Cae>"
        f"<Fch_cbte>20261218</Fch_cbte><Resultado>{result}</Resultado><Reproceso>N</Reproceso>"
        f"<Motivos_Obs>{observations}</Motivos_Obs></FEXResultAuth>"
    )
    return _fex("FEXAuthorize", auth, error)


def fex_cmp_answer(
    request_id: int, number: int, total: str, rate: str, date: str = "20261218", cae: str = CAE,
    point_of_sale: int = 4, client: str = "Acme Inc.", tax_id: str = "12-3456789",
    voucher_type: int = 19, cancels: tuple[int, int, int] | None = None,
) -> tuple[int, str]:
    """
    As homologación answers (2026-12-31): the client as it was sent, amounts without trailing zeros.
    `cancels` (type, punto de venta, number): the invoice a credit note (voucher_type 21) names.
    """
    associated = (
        f"<Cmps_asoc><Cmp_asoc><Cbte_tipo>{cancels[0]}</Cbte_tipo><Cbte_punto_vta>{cancels[1]}</Cbte_punto_vta>"
        f"<Cbte_nro>{cancels[2]}</Cbte_nro><Cbte_cuit>{CUIT}</Cbte_cuit></Cmp_asoc></Cmps_asoc>"
        if cancels else ""
    )
    return _fex("FEXGetCMP", (
        f"<FEXResultGet><Id>{request_id}</Id><Fecha_cbte>{date}</Fecha_cbte><Cbte_tipo>{voucher_type}</Cbte_tipo>"
        f"<Punto_vta>{point_of_sale}</Punto_vta><Cbte_nro>{number}</Cbte_nro><Tipo_expo>2</Tipo_expo>"
        f"<Dst_cmp>212</Dst_cmp><Cliente>{client}</Cliente><Cuit_pais_cliente>0</Cuit_pais_cliente>"
        f"<Id_impositivo>{tax_id}</Id_impositivo><Moneda_Id>DOL</Moneda_Id>"
        f"<Moneda_ctz>{rate}</Moneda_ctz><Imp_total>{total}</Imp_total>{associated}<Idioma_cbte>2</Idioma_cbte>"
        f"<Fch_venc_Cae>{CAE_DUE}</Fch_venc_Cae><Cae>{cae}</Cae><Resultado>A</Resultado></FEXResultGet>"
    ))


def fex_cmp_not_found() -> tuple[int, str]:
    """As homologación answers (2026-12-20): error 1020, and a result block full of zeros."""
    return _fex("FEXGetCMP", (
        "<FEXResultGet><Id>0</Id><Cbte_tipo>0</Cbte_tipo><Punto_vta>0</Punto_vta><Cbte_nro>0</Cbte_nro>"
        "<Tipo_expo>0</Tipo_expo><Dst_cmp>0</Dst_cmp><Cuit_pais_cliente>0</Cuit_pais_cliente>"
        "<Moneda_ctz>0</Moneda_ctz><Imp_total>0</Imp_total><Idioma_cbte>0</Idioma_cbte></FEXResultGet>"
    ), (1020, "Comprobante inexistente"))


def fe_authorize_answer(
    number: int, result: str = "A", cae: str = CAE, observations: tuple[tuple[int, str], ...] = (),
    errors: tuple[tuple[int, str], ...] = (), point_of_sale: int = 3,
) -> tuple[int, str]:
    obs = "".join(f"<Obs><Code>{code}</Code><Msg>{msg}</Msg></Obs>" for code, msg in observations)
    errs = "".join(f"<Err><Code>{code}</Code><Msg>{msg}</Msg></Err>" for code, msg in errors)
    detail = (
        "<FeDetResp><FECAEDetResponse><Concepto>2</Concepto><DocTipo>80</DocTipo><DocNro>20111111112</DocNro>"
        f"<CbteDesde>{number}</CbteDesde><CbteHasta>{number}</CbteHasta><CbteFch>20261218</CbteFch>"
        f"<Resultado>{result}</Resultado>"
        + (f"<Observaciones>{obs}</Observaciones>" if obs else "")
        + f"<CAE>{cae if result == 'A' else ''}</CAE><CAEFchVto>{CAE_DUE if result == 'A' else ''}</CAEFchVto>"
        "</FECAEDetResponse></FeDetResp>"
    )
    return 200, soap(
        f'<FECAESolicitarResponse xmlns="{_FEV1}"><FECAESolicitarResult>'
        f"<FeCabResp><Cuit>{CUIT}</Cuit><PtoVta>{point_of_sale}</PtoVta><CbteTipo>11</CbteTipo>"
        f"<FchProceso>20261218120000</FchProceso><CantReg>1</CantReg><Resultado>{result}</Resultado>"
        f"<Reproceso>N</Reproceso></FeCabResp>{detail}"
        + (f"<Errors>{errs}</Errors>" if errs else "")
        + "</FECAESolicitarResult></FECAESolicitarResponse>"
    )


def fe_refused_answer(code: int, message: str) -> tuple[int, str]:
    """Refused as a whole (no invoice detail), e.g. a refused ticket (600) or an internal error (501)."""
    return 200, soap(
        f'<FECAESolicitarResponse xmlns="{_FEV1}"><FECAESolicitarResult>'
        f"<Errors><Err><Code>{code}</Code><Msg>{message}</Msg></Err></Errors>"
        "</FECAESolicitarResult></FECAESolicitarResponse>"
    )


def fe_consult_answer(
    number: int, total: str, doc_number: int = 20111111112, date: str = "20261218",
    service_from: str = "20261101", service_to: str = "20261130", cae: str = CAE, point_of_sale: int = 3,
    voucher_type: int = 11, cancels: tuple[int, int, int] | None = None,
) -> tuple[int, str]:
    """`cancels` (type, punto de venta, number): the invoice a credit note (voucher_type 13) names."""
    associated = (
        f"<CbtesAsoc><CbteAsoc><Tipo>{cancels[0]}</Tipo><PtoVta>{cancels[1]}</PtoVta><Nro>{cancels[2]}</Nro>"
        f"<Cuit>{CUIT}</Cuit><CbteFch>20261218</CbteFch></CbteAsoc></CbtesAsoc>"
        if cancels else ""
    )
    return 200, soap(
        f'<FECompConsultarResponse xmlns="{_FEV1}"><FECompConsultarResult><ResultGet>'
        f"<Concepto>2</Concepto><DocTipo>80</DocTipo><DocNro>{doc_number}</DocNro>"
        f"<CbteDesde>{number}</CbteDesde><CbteHasta>{number}</CbteHasta><CbteFch>{date}</CbteFch>"
        f"<ImpTotal>{total}</ImpTotal><ImpTotConc>0</ImpTotConc><ImpNeto>{total}</ImpNeto><ImpOpEx>0</ImpOpEx>"
        f"<ImpTrib>0</ImpTrib><ImpIVA>0</ImpIVA><FchServDesde>{service_from}</FchServDesde>"
        f"<FchServHasta>{service_to}</FchServHasta><FchVtoPago>20261228</FchVtoPago><MonId>PES</MonId>"
        f"<MonCotiz>1</MonCotiz>{associated}<Resultado>A</Resultado><CodAutorizacion>{cae}</CodAutorizacion>"
        f"<EmisionTipo>CAE</EmisionTipo><FchVto>{CAE_DUE}</FchVto><FchProceso>20261218120000</FchProceso>"
        f"<PtoVta>{point_of_sale}</PtoVta><CbteTipo>{voucher_type}</CbteTipo>"
        "</ResultGet></FECompConsultarResult></FECompConsultarResponse>"
    )


def fe_consult_not_found() -> tuple[int, str]:
    """As homologación answers (2026-12-20)."""
    return 200, soap(
        f'<FECompConsultarResponse xmlns="{_FEV1}"><FECompConsultarResult>'
        "<Errors><Err><Code>602</Code><Msg>No existen datos en nuestros registros para los parametros ingresados."
        "</Msg></Err></Errors></FECompConsultarResult></FECompConsultarResponse>"
    )
