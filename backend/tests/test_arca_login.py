"""
Logging in to ARCA and reading the last numbers (services/arca: soap, wsaa,
tickets, wsfe, wsfex, last_numbers; /api/arca/credentials and /last-numbers).
ARCA is stubbed at the HTTP session: no network.
"""
import base64
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree

import pytest
import requests
from cryptography.hazmat.primitives.serialization.pkcs7 import load_der_pkcs7_certificates
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.arca import get_arca_transport
from app.main import app
from app.models import ArcaAccessTicket, ArcaRequestLog
from app.services.arca.errors import ArcaRejected, ArcaUnavailable, ArcaUnexpectedAnswer
from app.services.arca.last_numbers import InvoiceType, last_numbers
from app.services.arca.tickets import get_ticket
from app.services.arca.transport import LOGIN_READ_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS, Outcome, Service
from app.services.arca.wsaa import login_request_xml, parse_ticket, sign_login_request
from app.settings import settings
from tests.arca_fakes import (
    CUIT,
    HOMO,
    SIGN,
    TOKEN,
    FakeArca,
    cert_b64,
    fault_answer,
    key_b64,
    make_certificate,
    make_credentials,
    soap,
    ticket_answer,
    wsfe_answer,
    wsfex_answer,
)

CREDENTIALS = make_credentials()
NOW = datetime(2026, 12, 18, 15, 0, 30, 999, tzinfo=timezone.utc)


@pytest.fixture
def arca() -> FakeArca:
    return FakeArca()


def ticket(db: Session, arca: FakeArca, service: Service = Service.WSFE, credentials=CREDENTIALS):
    return get_ticket(db, arca.transport(), HOMO, service, credentials)


def numbers(db: Session, arca: FakeArca) -> dict:
    return {result.invoice_type: result for result in last_numbers(db, arca.transport(), CREDENTIALS, 2)}


def log_rows(db: Session) -> list[ArcaRequestLog]:
    return list(db.scalars(select(ArcaRequestLog)))


# --- The login request --------------------------------------------------------

def test_login_request_follows_wsaa_rules():
    root = ElementTree.fromstring(login_request_xml(Service.WSFEX, NOW))
    assert root.tag == "loginTicketRequest" and root.get("version") == "1.0"
    assert [child.tag for child in root] == ["header", "service"]
    assert [child.tag for child in root[0]] == ["uniqueId", "generationTime", "expirationTime"]
    assert root.findtext("service") == "wsfex"
    assert 0 <= int(root.findtext("header/uniqueId")) < 2**32
    assert root.findtext("header/generationTime") == "2026-12-18T11:55:30-03:00"  # a bit in the past
    assert root.findtext("header/expirationTime") == "2026-12-18T12:10:30-03:00"


def test_signed_request_carries_the_request_and_the_certificate():
    request_xml = login_request_xml(Service.WSFE, NOW)
    signed = base64.b64decode(sign_login_request(request_xml, CREDENTIALS), validate=True)
    assert request_xml in signed
    assert load_der_pkcs7_certificates(signed) == [CREDENTIALS.certificate]


@pytest.mark.parametrize("xml", [
    "", "nope", "<loginTicketResponse/>",
    "<r><header><generationTime>2026-12-18T12:00:00</generationTime><expirationTime>2026-12-19T00:00:00</expirationTime>"
    "</header><credentials><token>t</token><sign>s</sign></credentials></r>",  # no offset: which hour is it?
    "<r><header><generationTime>2026-12-18T12:00:00-03:00</generationTime><expirationTime>2026-12-19T00:00:00-03:00"
    "</expirationTime></header><credentials><token>t</token><sign/></credentials></r>",
])
def test_unusable_tickets_are_refused(xml):
    with pytest.raises(ArcaUnexpectedAnswer):
        parse_ticket(xml)


# --- Tickets ------------------------------------------------------------------

def test_ticket_is_obtained_once_and_reused(db_session, arca):
    first = ticket(db_session, arca)
    assert (first.token, first.sign) == (TOKEN, SIGN)
    assert first.expires_at - first.generated_at == timedelta(hours=12)
    assert abs(first.generated_at - datetime.now(timezone.utc).replace(tzinfo=None)) < timedelta(minutes=1)  # UTC
    assert ticket(db_session, arca) == first
    assert len(arca.sent) == 1
    assert arca.sent[0].timeout[1] == LOGIN_READ_TIMEOUT_SECONDS
    assert SIGN not in repr(first) and TOKEN not in repr(first)


def test_each_service_has_its_own_ticket(db_session, arca):
    ticket(db_session, arca, Service.WSFE)
    ticket(db_session, arca, Service.WSFEX)
    assert len(arca.calls(Service.WSAA)) == 2


def test_expiring_ticket_is_replaced(db_session, arca):
    arca.answers[Service.WSAA] = ticket_answer(hours=0.05, token="old")  # 3 minutes left
    ticket(db_session, arca)
    arca.answers[Service.WSAA] = ticket_answer(token="new")
    assert ticket(db_session, arca).token == "new"
    assert [row.token for row in db_session.scalars(select(ArcaAccessTicket))] == ["new"]


def test_another_certificate_needs_its_own_ticket(db_session, arca):
    ticket(db_session, arca)
    ticket(db_session, arca, credentials=make_credentials())
    assert len(arca.sent) == 2


def test_login_is_logged_without_secrets(db_session, arca):
    ticket(db_session, arca)
    row = log_rows(db_session)[0]
    assert (row.service, row.operation, row.outcome) == ("wsaa", "loginCms", "answered")
    assert "in0" in row.request_body and "loginCmsReturn" in row.response_body
    signed = ElementTree.fromstring(arca.sent[0].body).find(".//{*}in0").text
    assert signed not in row.request_body
    assert TOKEN not in row.response_body and SIGN not in row.response_body


def test_refused_login_is_logged_and_not_retried(db_session, arca):
    arca.answers[Service.WSAA] = fault_answer("coe.alreadyAuthenticated", "El CEE ya posee un TA valido")
    with pytest.raises(ArcaRejected) as caught:
        ticket(db_session, arca)
    assert (caught.value.code, caught.value.message) == ("coe.alreadyAuthenticated", "El CEE ya posee un TA valido")
    assert len(arca.sent) == 1
    db_session.rollback()  # what's left was committed
    assert [(row.outcome, row.http_status) for row in log_rows(db_session)] == [("http_error", 500)]
    assert db_session.scalars(select(ArcaAccessTicket)).all() == []


def test_two_functions_at_once_log_in_once(migrated_engine, arca):
    """Real connections and commits, so the lock between transactions is what's tested."""
    def slow_login():
        time.sleep(0.5)
        return ticket_answer()

    def ask(_):
        with Session(migrated_engine) as db:
            return ticket(db, arca).token

    arca.answers[Service.WSAA] = slow_login
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            assert list(pool.map(ask, range(3))) == [TOKEN] * 3
        assert len(arca.sent) == 1
    finally:
        with Session(migrated_engine) as db:
            db.execute(delete(ArcaAccessTicket))
            db.execute(delete(ArcaRequestLog))
            db.commit()


# --- Last numbers -------------------------------------------------------------

def test_last_numbers_of_both_types(db_session, arca):
    results = numbers(db_session, arca)
    assert {key: result.number for key, result in results.items()} == {InvoiceType.E: 12, InvoiceType.C: 7}

    wsfe = ElementTree.fromstring(arca.calls(Service.WSFE)[0].body)
    ns = "{http://ar.gov.afip.dif.FEV1/}"
    assert [wsfe.findtext(f".//{ns}{name}") for name in ("Token", "Cuit", "PtoVta", "CbteTipo")] == [TOKEN, CUIT, "2", "11"]
    assert arca.calls(Service.WSFE)[0].headers["SOAPAction"] == f'"{ns[1:-1]}FECompUltimoAutorizado"'
    assert arca.calls(Service.WSFE)[0].timeout[1] == READ_TIMEOUT_SECONDS

    wsfex = ElementTree.fromstring(arca.calls(Service.WSFEX)[0].body)
    ns = "{http://ar.gov.afip.dif.fexv1/}"
    auth = wsfex.find(f".//{ns}Auth")
    assert {child.tag.removeprefix(ns): child.text for child in auth} == {
        "Token": TOKEN, "Sign": SIGN, "Cuit": CUIT, "Pto_venta": "2", "Cbte_Tipo": "19",
    }

    rows = log_rows(db_session)
    assert len(rows) == 4
    assert not [row for row in rows if TOKEN in row.request_body or SIGN in row.request_body]


def test_one_type_failing_does_not_hide_the_other(db_session, arca):
    arca.answers[Service.WSFEX] = requests.ReadTimeout()
    results = numbers(db_session, arca)
    assert results[InvoiceType.C].number == 7
    assert isinstance(results[InvoiceType.E].error, ArcaUnavailable)
    assert results[InvoiceType.E].error.outcome is Outcome.TIMEOUT


@pytest.mark.parametrize("service,invoice_type,answer,code", [
    (Service.WSFE, InvoiceType.C, wsfe_answer(error=(600, "ValidacionDeToken")), "600"),
    (Service.WSFEX, InvoiceType.E, wsfex_answer(error=(1000, "Usuario no autorizado")), "1000"),
])
def test_refused_ticket_is_dropped(db_session, arca, service, invoice_type, answer, code):
    arca.answers[Service.WSAA] = ticket_answer(age=timedelta(minutes=11))
    good = arca.answers[service]
    arca.answers[service] = answer
    result = numbers(db_session, arca)[invoice_type]
    assert result.number is None and result.error.code == code
    assert service.value not in db_session.scalars(select(ArcaAccessTicket.service)).all()

    arca.answers[service] = good
    assert numbers(db_session, arca)[invoice_type].number
    assert len(arca.calls(Service.WSAA)) == 3  # one per service, and one more after the refusal


def test_recent_refused_ticket_is_kept_so_the_reason_stays_visible(db_session, arca):
    """WSAA wouldn't give another ticket yet: asking again must repeat WSFE's own words."""
    arca.answers[Service.WSFE] = wsfe_answer(error=(600, "No aparecio CUIT en lista de relaciones"))
    for _ in range(2):
        assert numbers(db_session, arca)[InvoiceType.C].error.code == "600"
    assert len(arca.calls(Service.WSAA)) == 2  # one per service


def test_other_refusals_keep_the_ticket(db_session, arca):
    arca.answers[Service.WSFE] = wsfe_answer(error=(11002, "El punto de venta no se encuentra habilitado"))
    assert numbers(db_session, arca)[InvoiceType.C].error.code == "11002"
    assert set(db_session.scalars(select(ArcaAccessTicket.service))) == {"wsfe", "wsfex"}


@pytest.mark.parametrize("answer,error", [
    ((200, ""), ArcaUnexpectedAnswer),
    ((200, "<html>Mantenimiento<br></html>"), ArcaUnexpectedAnswer),
    ((200, soap("")), ArcaUnexpectedAnswer),
    ((200, soap("<otra/>")), ArcaUnexpectedAnswer),
    (wsfex_answer(), ArcaUnexpectedAnswer),  # another service's answer
    ((503, ""), ArcaUnavailable),
    ((503, "<html/>"), ArcaUnavailable),
    ((502, "Bad gateway"), ArcaUnavailable),
    ((302, ""), ArcaUnavailable),
])
def test_unintelligible_answers_never_become_a_number(db_session, arca, answer, error):
    arca.answers[Service.WSFE] = answer
    result = numbers(db_session, arca)[InvoiceType.C]
    assert result.number is None
    assert type(result.error) is error


# --- API ----------------------------------------------------------------------

@pytest.fixture
def configure(monkeypatch):
    def _configure(certificate=CREDENTIALS.certificate) -> None:
        monkeypatch.setattr(settings, "arca_cuit", CUIT)
        monkeypatch.setattr(settings, "arca_cert_b64", SecretStr(cert_b64(certificate)))
        monkeypatch.setattr(settings, "arca_key_b64", SecretStr(key_b64()))
    return _configure


@pytest.fixture
def arca_api(client, arca, monkeypatch):
    monkeypatch.setattr(settings, "arca_enabled", True)
    app.dependency_overrides[get_arca_transport] = arca.transport
    yield client
    app.dependency_overrides.pop(get_arca_transport, None)


def test_api_without_credentials(arca_api, arca):
    assert arca_api.get("/api/arca/credentials").json() == {"state": "missing", "expires_at": None}
    resp = arca_api.post("/api/arca/last-numbers", json={"point_of_sale": 2})
    assert resp.status_code == 503
    assert arca.sent == []


def test_api_credentials_states(client, configure, monkeypatch):
    configure()
    body = client.get("/api/arca/credentials").json()
    assert body["state"] == "ready"
    assert datetime.fromisoformat(body["expires_at"]) == CREDENTIALS.expires_at
    configure(make_certificate(days=-1))
    body = client.get("/api/arca/credentials").json()
    assert body["state"] == "expired" and body["expires_at"]
    monkeypatch.setattr(settings, "arca_cuit", "27123456780")
    assert client.get("/api/arca/credentials").json() == {"state": "invalid", "expires_at": None}


def test_api_last_number_of_one_type_asks_only_that_service(arca_api, arca, configure):
    """The status line on "Emitir factura": the other type's service being down must not slow it."""
    configure()
    resp = arca_api.post("/api/arca/last-numbers", json={"point_of_sale": 2, "invoice_type": "E"})
    assert resp.status_code == 200
    assert [result["invoice_type"] for result in resp.json()["results"]] == ["E"]
    assert arca.sent and not any(sent.service is Service.WSFE for sent in arca.sent)
    assert arca_api.post("/api/arca/last-numbers", json={"point_of_sale": 2, "invoice_type": "A"}).status_code == 422


def test_api_last_numbers(arca_api, arca, configure):
    configure()
    arca.answers[Service.WSFEX] = wsfex_answer(0)
    resp = arca_api.post("/api/arca/last-numbers", json={"point_of_sale": 2})
    assert resp.status_code == 200
    assert resp.json() == {"point_of_sale": 2, "results": [
        {"invoice_type": "E", "number": 0, "problem": None},
        {"invoice_type": "C", "number": 7, "problem": None},
    ]}


@pytest.mark.parametrize("answer,problem", [
    (fault_answer("coe.alreadyAuthenticated", "x"), "Esperá unos 10 minutos"),
    (fault_answer("coe.notAuthorized", "x"), "no está autorizado para este servicio"),
    (fault_answer("cms.bad", "CMS no es valido"), "ARCA rechazó la consulta: CMS no es valido (código cms.bad)"),
    (requests.ConnectTimeout(), "ARCA no respondió a tiempo."),
    ((200, "nope"), "no pudo interpretar"),
])
def test_api_explains_problems(arca_api, arca, configure, answer, problem):
    configure()
    arca.answers[Service.WSAA] = answer
    results = arca_api.post("/api/arca/last-numbers", json={"point_of_sale": 2}).json()["results"]
    assert all(result["number"] is None and problem in result["problem"] for result in results)


@pytest.mark.parametrize("point_of_sale", [0, -1, 99999, "x", None, 1.5])
def test_api_validates_the_point_of_sale(arca_api, arca, configure, point_of_sale):
    configure()
    assert arca_api.post("/api/arca/last-numbers", json={"point_of_sale": point_of_sale}).status_code == 422
    assert arca.sent == []


def test_api_makes_no_calls_when_disabled(arca_api, arca, configure, monkeypatch):
    configure()
    monkeypatch.setattr(settings, "arca_enabled", False)
    assert arca_api.post("/api/arca/last-numbers", json={"point_of_sale": 2}).status_code == 503
    assert arca.sent == []
