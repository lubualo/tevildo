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
    """Answers each service with (status, body), an exception, or a function returning either."""

    def __init__(self) -> None:
        self.answers = {Service.WSAA: ticket_answer(), Service.WSFE: wsfe_answer(7), Service.WSFEX: wsfex_answer(12)}
        self.sent: list[SimpleNamespace] = []
        self._services = {url: service for (environment, service), url in ENDPOINTS.items() if environment is HOMO}

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None

    def request(self, method, url, data, headers, timeout, allow_redirects):
        service = self._services[url]  # production addresses aren't here: calling one fails
        self.sent.append(SimpleNamespace(service=service, body=data.decode("utf-8"), headers=headers, timeout=timeout))
        answer = self.answers[service]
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
