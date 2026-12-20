"""
HTTP transport to ARCA's web services: endpoints, TLS and timeouts.

Every call goes through `ArcaTransport.send`, which never raises for a network
problem: it returns an `ArcaCall` that says how the call ended, so failures can
be logged (request_log.py) and shown like any other answer.
"""
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum

import requests
from requests.adapters import HTTPAdapter

CONNECT_TIMEOUT_SECONDS = 5
READ_TIMEOUT_SECONDS = 15
# WSAA has taken 10 s to answer. Giving up on a login is costly: ARCA may have
# made the ticket already, and then refuses to make another for a while.
LOGIN_READ_TIMEOUT_SECONDS = 45

# ARCA's production invoice host (servicios1.afip.gov.ar) offers a 1024-bit
# Diffie-Hellman key, which OpenSSL refuses ("dh key too small"). Leaving DHE
# out makes it pick another key exchange, so the security level stays at
# OpenSSL's default. That host has no ECDHE, hence the RSA key exchange at the
# end of the list; the other hosts use ECDHE. Checked against both environments
# on 2026-12-18.
ARCA_CIPHERS = "@SECLEVEL=2:ECDHE+AESGCM:ECDHE+CHACHA20:ECDHE+AES:kRSA+AESGCM:!aNULL:!eNULL:!SHA1"


class Environment(StrEnum):
    HOMOLOGACION = "homologacion"  # ARCA's test environment: nothing issued there is real
    PRODUCCION = "produccion"


class Service(StrEnum):
    WSAA = "wsaa"  # login: hands out the access tickets
    WSFE = "wsfe"  # Factura C (WSFEv1)
    WSFEX = "wsfex"  # Factura E (WSFEXv1)


ENDPOINTS: dict[tuple[Environment, Service], str] = {
    (Environment.HOMOLOGACION, Service.WSAA): "https://wsaahomo.afip.gov.ar/ws/services/LoginCms",
    (Environment.HOMOLOGACION, Service.WSFE): "https://wswhomo.afip.gov.ar/wsfev1/service.asmx",
    (Environment.HOMOLOGACION, Service.WSFEX): "https://wswhomo.afip.gov.ar/wsfexv1/service.asmx",
    (Environment.PRODUCCION, Service.WSAA): "https://wsaa.afip.gov.ar/ws/services/LoginCms",
    (Environment.PRODUCCION, Service.WSFE): "https://servicios1.afip.gov.ar/wsfev1/service.asmx",
    (Environment.PRODUCCION, Service.WSFEX): "https://servicios1.afip.gov.ar/wsfexv1/service.asmx",
}


class Outcome(StrEnum):
    """How a call ended at the HTTP level (not whether ARCA liked the request)."""
    ANSWERED = "answered"  # 2xx
    HTTP_ERROR = "http_error"
    TIMEOUT = "timeout"
    TLS_ERROR = "tls_error"
    CONNECTION_ERROR = "connection_error"


@dataclass(frozen=True)
class ArcaRequest:
    environment: Environment
    service: Service
    operation: str
    method: str  # "GET" | "POST"
    url: str
    body: str | None = None
    soap_action: str | None = None
    read_timeout: int = READ_TIMEOUT_SECONDS


@dataclass(frozen=True)
class ArcaCall:
    """A finished call: the request, plus its answer or its failure."""
    request: ArcaRequest
    requested_at: datetime  # naive UTC
    duration_ms: int
    outcome: Outcome
    http_status: int | None = None
    response_body: str | None = None


def arca_ssl_context() -> ssl.SSLContext:
    """Certificate and host name checks stay on (TLS 1.2 or later); only the ciphers differ."""
    context = ssl.create_default_context()
    context.set_ciphers(ARCA_CIPHERS)
    return context


class _ArcaAdapter(HTTPAdapter):
    """Uses ARCA's TLS context. Mounted on the ARCA session only."""

    def init_poolmanager(self, *args, **kwargs) -> None:
        super().init_poolmanager(*args, ssl_context=arca_ssl_context(), **kwargs)


def arca_session() -> requests.Session:
    session = requests.Session()
    session.mount("https://", _ArcaAdapter())
    return session


class ArcaTransport:
    def __init__(self, session_factory: Callable[[], requests.Session] = arca_session) -> None:
        self._session_factory = session_factory

    def send(self, request: ArcaRequest) -> ArcaCall:
        headers = {}
        if request.body is not None:
            headers = {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"{request.soap_action or ""}"'}
        requested_at = datetime.now(timezone.utc).replace(tzinfo=None)
        started = time.monotonic()
        http_status: int | None = None
        response_body: str | None = None
        try:
            # A session per call: sessions aren't thread-safe, and health checks run in parallel
            with self._session_factory() as session:
                response = session.request(
                    request.method,
                    request.url,
                    data=request.body.encode("utf-8") if request.body is not None else None,
                    headers=headers,
                    timeout=(CONNECT_TIMEOUT_SECONDS, request.read_timeout),
                    # ARCA's services don't redirect: following one could send a request elsewhere
                    allow_redirects=False,
                )
            http_status = response.status_code
            response_body = response.content.decode("utf-8", errors="replace")
            outcome = Outcome.ANSWERED if 200 <= http_status < 300 else Outcome.HTTP_ERROR
        except requests.Timeout:
            outcome = Outcome.TIMEOUT
        except requests.exceptions.SSLError:
            outcome = Outcome.TLS_ERROR
        except requests.RequestException:
            outcome = Outcome.CONNECTION_ERROR
        return ArcaCall(
            request=request,
            requested_at=requested_at,
            duration_ms=round((time.monotonic() - started) * 1000),
            outcome=outcome,
            http_status=http_status,
            response_body=response_body,
        )
