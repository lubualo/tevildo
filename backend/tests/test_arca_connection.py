"""
Reaching ARCA (services/arca, POST /api/arca/check): transport, request log
and health checks. ARCA is stubbed at the HTTP session: no network.
"""
import ssl
from types import SimpleNamespace

import pytest
import requests
from sqlalchemy import select

from app.api.arca import get_arca_transport
from app.main import app
from app.models import ArcaRequestLog
from app.services.arca.health import Health, check_arca, health_request, judge
from app.services.arca.request_log import REDACTED, record_calls, redact
from app.services.arca.transport import (
    ENDPOINTS,
    ArcaTransport,
    Environment,
    Outcome,
    Service,
    arca_session,
    arca_ssl_context,
)
from app.settings import settings

HOMO, PROD = Environment.HOMOLOGACION, Environment.PRODUCCION

WSAA_WSDL = '<?xml version="1.0"?><wsdl:definitions xmlns:wsdl="http://schemas.xmlsoap.org/wsdl/"/>'


def dummy_answer(service: Service, db_server: str = "OK") -> str:
    """The shape WSFEv1 and WSFEXv1 answer with (recorded 2026-12-18)."""
    namespace, operation = {
        Service.WSFE: ("http://ar.gov.afip.dif.FEV1/", "FEDummy"),
        Service.WSFEX: ("http://ar.gov.afip.dif.fexv1/", "FEXDummy"),
    }[service]
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
        f'<{operation}Response xmlns="{namespace}"><{operation}Result>'
        f"<AppServer>OK</AppServer><DbServer>{db_server}</DbServer><AuthServer>OK</AuthServer>"
        f"</{operation}Result></{operation}Response></soap:Body></soap:Envelope>"
    )


def healthy_answer(service: Service) -> str:
    return WSAA_WSDL if service is Service.WSAA else dummy_answer(service)


class FakeSession:
    """Answers by URL with (status, body), or raises the exception given for it."""

    def __init__(self, answers: dict) -> None:
        self.answers = answers
        self.sent: list[SimpleNamespace] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None

    def request(self, method, url, **kwargs):
        self.sent.append(SimpleNamespace(method=method, url=url, **kwargs))
        answer = self.answers[url]
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        return SimpleNamespace(status_code=status, content=body.encode("utf-8"))


def healthy_answers() -> dict:
    return {health_request(env, service).url: (200, healthy_answer(service)) for env, service in ENDPOINTS}


def send(answer, environment=HOMO, service=Service.WSFE):
    request = health_request(environment, service)
    session = FakeSession({request.url: answer})
    return ArcaTransport(lambda: session).send(request), session


# --- TLS ----------------------------------------------------------------------

def test_tls_drops_dhe_but_keeps_every_check():
    context = arca_ssl_context()
    names = [cipher["name"] for cipher in context.get_ciphers()]
    assert not [name for name in names if name.startswith("DHE-")]
    assert "AES256-GCM-SHA384" in names  # what ARCA's production invoice host accepts
    assert context.security_level == 2
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2


def test_arca_session_uses_the_arca_tls_context():
    adapter = arca_session().get_adapter("https://servicios1.afip.gov.ar/")
    context = adapter.poolmanager.connection_pool_kw["ssl_context"]
    assert not [c["name"] for c in context.get_ciphers() if c["name"].startswith("DHE-")]


# --- Transport ----------------------------------------------------------------

def test_send_posts_the_soap_request():
    call, session = send((200, dummy_answer(Service.WSFE)))
    sent = session.sent[0]
    assert (sent.method, sent.url) == ("POST", ENDPOINTS[HOMO, Service.WSFE])
    assert sent.headers["SOAPAction"] == '"http://ar.gov.afip.dif.FEV1/FEDummy"'
    assert b'<FEDummy xmlns="http://ar.gov.afip.dif.FEV1/"/>' in sent.data
    assert sent.timeout and sent.allow_redirects is False
    assert (call.outcome, call.http_status) == (Outcome.ANSWERED, 200)
    assert call.duration_ms >= 0 and call.requested_at.tzinfo is None


@pytest.mark.parametrize("error,outcome", [
    (requests.ConnectTimeout(), Outcome.TIMEOUT),
    (requests.ReadTimeout(), Outcome.TIMEOUT),
    (requests.exceptions.SSLError("dh key too small"), Outcome.TLS_ERROR),
    (requests.ConnectionError("reset"), Outcome.CONNECTION_ERROR),
])
def test_network_failures_become_outcomes(error, outcome):
    call, _ = send(error)
    assert call.outcome is outcome
    assert call.http_status is None and call.response_body is None
    assert judge(call).health is Health.UNREACHABLE


@pytest.mark.parametrize("status", [302, 403, 500])
def test_non_2xx_is_an_http_error(status):
    call, _ = send((status, "<html/>"))
    assert (call.outcome, call.http_status) == (Outcome.HTTP_ERROR, status)
    assert judge(call).health is Health.DEGRADED


# --- Health -------------------------------------------------------------------

@pytest.mark.parametrize("service", list(Service))
def test_healthy_answers(service):
    call, _ = send((200, healthy_answer(service)), service=service)
    assert judge(call).health is Health.OK


@pytest.mark.parametrize("service,body", [
    (Service.WSFE, dummy_answer(Service.WSFE, db_server="ERROR")),
    (Service.WSFEX, dummy_answer(Service.WSFE)),  # another service's answer
    (Service.WSFE, "<html>Mantenimiento</html>"),
    (Service.WSFE, "not xml"),
    (Service.WSAA, "<html>Mantenimiento</html>"),
    (Service.WSAA, ""),
])
def test_unexpected_answers_are_degraded(service, body):
    call, _ = send((200, body), service=service)
    assert judge(call).health is Health.DEGRADED


# --- Request log --------------------------------------------------------------

@pytest.mark.parametrize("body", [
    "<Token>SECRET</Token>",
    "<ar:Sign>SECRET</ar:Sign>",
    '<token xsi:type="xsd:string">SECRET</token>',
    "<wsaa:in0>SECRET\nSECRET</wsaa:in0>",
    "<loginCmsReturn>&lt;token&gt;SECRET&lt;/token&gt;</loginCmsReturn>",
])
def test_redact_hides_secrets(body):
    redacted = redact(body)
    assert "SECRET" not in redacted
    assert REDACTED in redacted


def test_redact_keeps_everything_else():
    body = "<Auth><Token>SECRET</Token><Sign>SECRET</Sign><Cuit>20123456789</Cuit></Auth><Token/><PtoVta>1</PtoVta>"
    assert redact(body) == (
        f"<Auth><Token>{REDACTED}</Token><Sign>{REDACTED}</Sign><Cuit>20123456789</Cuit></Auth><Token/><PtoVta>1</PtoVta>"
    )
    assert redact(None) is None


def test_failed_calls_are_logged_too(db_session):
    call, _ = send(requests.ReadTimeout())
    record_calls(db_session, [call])
    row = db_session.scalars(select(ArcaRequestLog)).one()
    assert (row.environment, row.service, row.operation) == ("homologacion", "wsfe", "FEDummy")
    assert (row.outcome, row.http_status, row.response_body) == ("timeout", None, None)
    assert "FEDummy" in row.request_body


def test_check_covers_both_environments_and_logs_each_call(db_session):
    answers = healthy_answers()
    answers[ENDPOINTS[PROD, Service.WSFEX]] = requests.exceptions.SSLError("dh key too small")
    checks = check_arca(db_session, ArcaTransport(lambda: FakeSession(answers)))

    assert {(c.environment, c.service) for c in checks} == set(ENDPOINTS)
    not_ok = [c for c in checks if c.health is not Health.OK]
    assert [(c.environment, c.service, c.outcome) for c in not_ok] == [(PROD, Service.WSFEX, Outcome.TLS_ERROR)]
    rows = db_session.scalars(select(ArcaRequestLog)).all()
    assert {(r.environment, r.service) for r in rows} == {(e.value, s.value) for e, s in ENDPOINTS}


# --- API ----------------------------------------------------------------------

@pytest.fixture
def arca_answers(monkeypatch):
    """ARCA enabled, with a stubbed transport; tests may change the answers."""
    answers = healthy_answers()
    monkeypatch.setattr(settings, "arca_enabled", True)
    app.dependency_overrides[get_arca_transport] = lambda: ArcaTransport(lambda: FakeSession(answers))
    yield answers
    app.dependency_overrides.pop(get_arca_transport, None)


def test_api_reports_each_service(client, arca_answers):
    arca_answers[ENDPOINTS[HOMO, Service.WSFE]] = requests.ConnectTimeout()
    resp = client.post("/api/arca/check")
    assert resp.status_code == 200
    body = resp.json()
    assert body["checked_at"].endswith("Z")
    by_key = {(c["environment"], c["service"]): c for c in body["checks"]}
    assert len(by_key) == 6
    assert by_key["homologacion", "wsfe"]["health"] == "unreachable"
    assert by_key["homologacion", "wsfe"]["problem"] == "ARCA no respondió a tiempo."
    assert by_key["produccion", "wsfex"]["health"] == "ok"
    assert by_key["produccion", "wsfex"]["problem"] is None


def test_api_makes_no_calls_when_disabled(client, arca_answers, monkeypatch, db_session):
    monkeypatch.setattr(settings, "arca_enabled", False)
    resp = client.post("/api/arca/check")
    assert resp.status_code == 503
    assert resp.json() == {"detail": "La conexión con ARCA está desactivada en este servidor."}
    assert db_session.scalars(select(ArcaRequestLog)).all() == []
