"""
Can this server reach ARCA? Health checks that need no certificate.

- WSFEv1 and WSFEXv1 have a "Dummy" operation that reports on their own servers.
- WSAA has none, so its public service description (WSDL) is fetched instead.

Both environments are checked: production uses other hosts with another TLS
setup, so a working homologación says nothing about it. Nothing is issued and
no taxpayer data is sent.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import StrEnum
from xml.etree import ElementTree

from sqlalchemy.orm import Session

from app.services.arca.request_log import record_calls
from app.services.arca.transport import (
    ENDPOINTS,
    ArcaCall,
    ArcaRequest,
    ArcaTransport,
    Environment,
    Outcome,
    Service,
)

WSAA_WSDL_OPERATION = "WSDL"
_WSAA_WSDL_ROOT = "{http://schemas.xmlsoap.org/wsdl/}definitions"
# Service -> (XML namespace, operation)
_DUMMY_OPERATIONS = {
    Service.WSFE: ("http://ar.gov.afip.dif.FEV1/", "FEDummy"),
    Service.WSFEX: ("http://ar.gov.afip.dif.fexv1/", "FEXDummy"),
}
# What each Dummy reports on; all must say OK
_DUMMY_SERVERS = ("AppServer", "DbServer", "AuthServer")
_SERVER_OK = "OK"


class Health(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"  # ARCA answered, but says it isn't fully working (or not what we expect)
    UNREACHABLE = "unreachable"  # no answer got here


@dataclass(frozen=True)
class ServiceHealth:
    environment: Environment
    service: Service
    health: Health
    outcome: Outcome
    duration_ms: int


def _dummy_envelope(namespace: str, operation: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
        f'<soap:Body><{operation} xmlns="{namespace}"/></soap:Body>'
        "</soap:Envelope>"
    )


def health_request(environment: Environment, service: Service) -> ArcaRequest:
    endpoint = ENDPOINTS[environment, service]
    if service is Service.WSAA:
        return ArcaRequest(environment, service, WSAA_WSDL_OPERATION, "GET", f"{endpoint}?wsdl")
    namespace, operation = _DUMMY_OPERATIONS[service]
    return ArcaRequest(
        environment, service, operation, "POST", endpoint,
        body=_dummy_envelope(namespace, operation), soap_action=f"{namespace}{operation}",
    )


def _answer_is_healthy(service: Service, body: str) -> bool:
    try:
        root = ElementTree.fromstring(body.encode("utf-8"))
    except ElementTree.ParseError:
        return False
    if service is Service.WSAA:
        return root.tag == _WSAA_WSDL_ROOT
    namespace, _ = _DUMMY_OPERATIONS[service]
    return all(
        (root.findtext(f".//{{{namespace}}}{server}") or "").strip() == _SERVER_OK for server in _DUMMY_SERVERS
    )


def judge(call: ArcaCall) -> ServiceHealth:
    if call.outcome is Outcome.ANSWERED:
        healthy = _answer_is_healthy(call.request.service, call.response_body or "")
        health = Health.OK if healthy else Health.DEGRADED
    elif call.outcome is Outcome.HTTP_ERROR:
        health = Health.DEGRADED
    else:
        health = Health.UNREACHABLE
    return ServiceHealth(
        environment=call.request.environment,
        service=call.request.service,
        health=health,
        outcome=call.outcome,
        duration_ms=call.duration_ms,
    )


def check_arca(db: Session, transport: ArcaTransport) -> list[ServiceHealth]:
    """Check every service in both environments at once; every call is logged."""
    health_requests = [health_request(environment, service) for environment, service in ENDPOINTS]
    with ThreadPoolExecutor(max_workers=len(health_requests)) as pool:
        calls = list(pool.map(transport.send, health_requests))
    record_calls(db, calls)
    return [judge(call) for call in calls]
