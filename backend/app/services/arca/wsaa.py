"""
Logging in to ARCA (WSAA): a signed request in, an access ticket out.

The request (TRA) says which service Tevildo wants to use. It is signed with
the private key, which proves who is asking, and WSAA answers with a ticket
(token + signature) that the invoice services accept for about 12 hours.

Asking again too soon is refused (coe.alreadyAuthenticated), so callers go
through tickets.py, which keeps the current ticket.
"""
import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.hazmat.primitives.serialization.pkcs7 import PKCS7Options, PKCS7SignatureBuilder

from app.services.arca.credentials import ArcaCredentials
from app.services.arca.errors import ArcaUnexpectedAnswer
from app.services.arca.soap import CallLog, call_operation
from app.services.arca.transport import LOGIN_READ_TIMEOUT_SECONDS, ArcaTransport, Environment, Service
from app.services.windows import ARGENTINA_TZ

LOGIN_OPERATION = "loginCms"
# The request is dated a little in the past: WSAA refuses one "from the future"
# when its clock is behind ours
CLOCK_DIFFERENCE = timedelta(minutes=5)
# How long the request itself is valid (not the ticket, whose life WSAA sets)
REQUEST_LIFETIME = timedelta(minutes=10)


@dataclass(frozen=True)
class AccessTicket:
    token: str
    sign: str
    generated_at: datetime  # naive UTC, like every timestamp in the database
    expires_at: datetime  # naive UTC

    def __repr__(self) -> str:
        return f"AccessTicket(expires_at={self.expires_at})"  # never the token or signature


def login_request_xml(service: Service, now: datetime) -> bytes:
    """The TRA. `now` is an aware datetime."""
    now = now.astimezone(ARGENTINA_TZ).replace(microsecond=0)
    root = ElementTree.Element("loginTicketRequest", version="1.0")
    header = ElementTree.SubElement(root, "header")
    # An unsigned 32-bit integer; epoch seconds fit until 2106
    ElementTree.SubElement(header, "uniqueId").text = str(int(now.timestamp()))
    ElementTree.SubElement(header, "generationTime").text = (now - CLOCK_DIFFERENCE).isoformat()
    ElementTree.SubElement(header, "expirationTime").text = (now + REQUEST_LIFETIME).isoformat()
    ElementTree.SubElement(root, "service").text = service.value
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def sign_login_request(request_xml: bytes, credentials: ArcaCredentials) -> str:
    """The request signed as CMS, with the request and the certificate inside, in base64."""
    signed = (
        PKCS7SignatureBuilder()
        .set_data(request_xml)
        .add_signer(credentials.certificate, credentials.private_key, hashes.SHA256())
        .sign(Encoding.DER, [PKCS7Options.Binary])
    )
    return base64.b64encode(signed).decode("ascii")


def _naive_utc(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("timestamp without an offset")
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def parse_ticket(ticket_xml: str) -> AccessTicket:
    try:
        root = ElementTree.fromstring(ticket_xml.encode("utf-8"))
        token = (root.findtext("credentials/token") or "").strip()
        sign = (root.findtext("credentials/sign") or "").strip()
        generated_at = _naive_utc(root.findtext("header/generationTime") or "")
        expires_at = _naive_utc(root.findtext("header/expirationTime") or "")
    except (ElementTree.ParseError, ValueError):
        raise ArcaUnexpectedAnswer(LOGIN_OPERATION) from None
    if not token or not sign:
        raise ArcaUnexpectedAnswer(LOGIN_OPERATION)
    return AccessTicket(token=token, sign=sign, generated_at=generated_at, expires_at=expires_at)


def login(
    transport: ArcaTransport,
    environment: Environment,
    service: Service,
    credentials: ArcaCredentials,
    log: CallLog,
    now: datetime,
) -> AccessTicket:
    """Ask WSAA for a ticket to `service`. Raises ArcaError; never retries."""
    signed = sign_login_request(login_request_xml(service, now), credentials)
    answer = call_operation(
        transport, environment, Service.WSAA, LOGIN_OPERATION, log,
        read_timeout=LOGIN_READ_TIMEOUT_SECONDS, in0=signed,
    )
    return parse_ticket(str(answer))
