"""
Issuing invoices through ARCA (services/arca: wsfe, wsfex, issuance; services/
issue_check, invoice_pdf; /api/issuance). ARCA is the fake transport of
arca_fakes.py: nothing here reaches the network, and nothing is ever issued.
"""
import base64
import io
import json
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import count
from types import SimpleNamespace

import pdfplumber
import pytest
import requests
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.arca import get_arca_transport
from app.main import app
from app.models import ArcaIssuance, ArcaRequestLog, Invoice, InvoiceTemplate, StoredFile, UserSettings
from app.services.arca import issuance as service
from app.services.arca import wsfe, wsfex
from app.services.arca.authorization import Verdict
from app.services.arca.environment import ProductionRefused
from app.services.arca.errors import ArcaUnavailable
from app.services.arca.transport import Environment
from app.services.invoice_pdf import InvoiceDocument, qr_payload, qr_url, render_invoice
from app.services.issue_check import check_issue
from app.services.monotributo_status import CategoryTable, Profile
from app.services.storage import LocalStorage, StorageError, read_verified
from app.settings import settings
from tests.arca_fakes import (
    CAE,
    CUIT,
    SIGN,
    TOKEN,
    FakeArca,
    cert_b64,
    fe_authorize_answer,
    fe_consult_answer,
    fe_consult_not_found,
    fe_refused_answer,
    fex_authorize_answer,
    fex_cmp_answer,
    fex_cmp_not_found,
    fex_last_id_answer,
    fex_rate_answer,
    key_b64,
    make_credentials,
    wsfe_answer,
    wsfex_answer,
)

CREDENTIALS = make_credentials()
NOW = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)  # noon in Argentina, a Friday
TODAY = date(2026, 12, 18)
RATE = "1191.3840"  # what homologación gave for 2026-12-17
USD = Decimal("4500.00")
ARS = Decimal("160000.00")
CLIENT_CUIT = "20111111112"


class Clock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def arca() -> FakeArca:
    fake = FakeArca()
    fake.operations |= {
        "FEXGetLast_CMP": wsfex_answer(0),
        "FECompUltimoAutorizado": wsfe_answer(0),
        "FEXGetLast_ID": fex_last_id_answer(0),
        # A rate for Thursday only; asking for any other day gets ARCA's "no rate"
        "FEXGetPARAM_Ctz": lambda: fex_rate_answer(RATE if "2026-12-17" in fake.sent[-1].body else None),
        "FEXAuthorize": fex_authorize_answer(1, 1),
        "FECAESolicitar": fe_authorize_answer(1),
        # Read back, ARCA shows what the tests issue by default
        "FEXGetCMP": fex_cmp_answer(1, 1, "4500", "1191.384"),
        "FECompConsultar": fe_consult_answer(1, "160000"),
    }
    return fake


@pytest.fixture
def storage(tmp_path) -> LocalStorage:
    return LocalStorage(tmp_path)


@pytest.fixture
def issuer(db_session) -> UserSettings:
    row = UserSettings(
        id=str(uuid.uuid4()), company_name="Ana Pérez", income_type="services", activity_start_date="2026-02-01",
        issuer_address="Av. Siempreviva 742, CABA", gross_income_id="901-123456-7",
    )
    db_session.add(row)
    db_session.commit()
    return row


def _template(db, **values) -> InvoiceTemplate:
    template = InvoiceTemplate(id=str(uuid.uuid4()), payment_days=30, service_period="previous_month", **values)
    db.add(template)
    db.commit()
    return template


@pytest.fixture
def factura_e(db_session) -> InvoiceTemplate:
    return _template(
        db_session, name="Acme", invoice_type="E", point_of_sale=4, client_name="Acme Inc.",
        client_address="1 Main St, Springfield", client_country=212, client_tax_id="12-3456789", language=2,
        currency="USD", description="Software development services",
    )


@pytest.fixture
def factura_c(db_session) -> InvoiceTemplate:
    return _template(
        db_session, name="Enyare", invoice_type="C", point_of_sale=3, client_name="Enyare SA",
        doc_type=80, doc_number=CLIENT_CUIT, iva_condition=1, currency="ARS",
        description="Agenda online – 5 profesionales × $32.000",
    )


def issue(db, arca, storage, template, clock, number=1, rate=RATE, amount=None, ack=False, issue_date=TODAY):
    amount = amount or (USD if template.invoice_type == "E" else ARS)
    return service.issue(
        db, arca.transport(), CREDENTIALS, storage, service.IssueRequest(template.id, issue_date, amount),
        expected_number=number, expected_rate=Decimal(rate) if template.invoice_type == "E" else None,
        acknowledge_k=ack, clock=clock,
    )


def preview(db, arca, template, clock, amount=None, issue_date=TODAY):
    amount = amount or (USD if template.invoice_type == "E" else ARS)
    return service.preview(
        db, arca.transport(), CREDENTIALS, service.IssueRequest(template.id, issue_date, amount), clock=clock,
    )


def sent_json(arca: FakeArca, operation: str) -> str:
    (call,) = arca.called(operation)
    return call.body


# --- Pure rules ----------------------------------------------------------------

@pytest.mark.parametrize("rule, issue_date, expected", [
    ("previous_month", date(2026, 12, 18), (date(2026, 11, 1), date(2026, 11, 30))),
    ("previous_month", date(2026, 1, 5), (date(2025, 12, 1), date(2025, 12, 31))),
    ("current_month", date(2026, 2, 10), (date(2026, 2, 1), date(2026, 2, 28))),
])
def test_service_period(rule, issue_date, expected):
    assert service.service_period(rule, issue_date) == expected


def test_ars_total_rounds_half_up():
    assert service.ars_total(Decimal("0.01"), Decimal("0.5")) == Decimal("0.01")  # half-even would give 0.00
    assert service.ars_total(USD, Decimal(RATE)) == Decimal("5361228.00")


@pytest.mark.parametrize("invoice_type, issue_date, last, message", [
    ("E", TODAY + timedelta(days=1), None, "posterior a hoy"),
    ("E", TODAY - timedelta(days=6), None, "hasta 5 días"),
    ("C", TODAY - timedelta(days=11), None, "hasta 10 días"),
    ("C", TODAY - timedelta(days=3), TODAY - timedelta(days=1), "última factura C"),
])
def test_issue_date_window_follows_arca(invoice_type, issue_date, last, message):
    with pytest.raises(service.IssueRefused, match=message):
        service.check_issue_date(invoice_type, issue_date, TODAY, last)


def test_issue_date_window_edges_are_allowed():
    service.check_issue_date("E", TODAY - timedelta(days=5), TODAY)
    service.check_issue_date("C", TODAY - timedelta(days=10), TODAY, TODAY - timedelta(days=10))


def test_factura_c_request_follows_the_manual():
    request = wsfe.build_request(wsfe.FacturaC(
        3, 8, TODAY, ARS, 80, int(CLIENT_CUIT), 1, date(2026, 11, 1), date(2026, 11, 30), date(2027, 1, 17),
    ))
    assert request["FeCabReq"] == {"CantReg": 1, "PtoVta": 3, "CbteTipo": 11}
    (detail,) = request["FeDetReq"]["FECAEDetRequest"]
    assert detail == {
        "Concepto": 2, "DocTipo": 80, "DocNro": 20111111112, "CbteDesde": 8, "CbteHasta": 8, "CbteFch": "20261218",
        "ImpTotal": "160000.00", "ImpTotConc": "0.00", "ImpNeto": "160000.00", "ImpOpEx": "0.00", "ImpTrib": "0.00",
        "ImpIVA": "0.00", "FchServDesde": "20261101", "FchServHasta": "20261130", "FchVtoPago": "20270117",
        "MonId": "PES", "MonCotiz": "1", "CondicionIVAReceptorId": 1,
    }
    assert "CanMisMonExt" not in detail and "Iva" not in detail  # 10241; no IVA array for C


def test_factura_e_request_follows_the_manual():
    request = wsfex.build_request(wsfex.FacturaE(
        7, 4, 2, TODAY, USD, Decimal("1191.384012"), 212, "Acme Inc.", "1 Main St", "12-3456789", 2,
        "Software development", date(2027, 1, 17), "Service period: 01/11/2026 to 30/11/2026",
    ))
    assert request["Id"] == 7 and request["Cbte_Tipo"] == 19 and request["Tipo_expo"] == 2
    assert request["Moneda_Id"] == "DOL" and request["CanMisMonExt"] == "S"
    assert request["Moneda_ctz"] == "1191.384012"  # exactly, all 6 decimals
    assert request["Fecha_cbte"] == "20261218" and request["Fecha_pago"] == "20270117"
    assert request["Imp_total"] == "4500.00"
    assert request["Items"]["Item"] == [{
        "Pro_ds": "Software development", "Pro_qty": "1", "Pro_umed": 7, "Pro_precio_uni": "4500.00",
        "Pro_bonificacion": "0", "Pro_total_item": "4500.00",
    }]
    assert request["Permiso_existente"] == "" and "Incoterms" not in request  # services


def test_factura_e_sends_the_empty_export_permit_tag():
    """ARCA rejects a service invoice without the tag (1550), so the empty value must reach the XML."""
    from lxml import etree

    from app.services.arca.soap import _client
    from app.services.arca.transport import Service

    request = wsfex.build_request(wsfex.FacturaE(
        7, 4, 2, TODAY, USD, Decimal("1191.384012"), 212, "Acme Inc.", "1 Main St", "12-3456789", 2,
        "Software development", date(2027, 1, 17), "",
    ))
    client = _client(Service.WSFEX)
    envelope = client.create_message(
        client.service, "FEXAuthorize", Auth={"Token": "t", "Sign": "s", "Cuit": 20111111112}, Cmp=request
    )
    tags = [etree.QName(element).localname for element in envelope.iter()]
    assert tags[tags.index("Tipo_expo") + 1] == "Permiso_existente"
    permit = next(element for element in envelope.iter() if etree.QName(element).localname == "Permiso_existente")
    assert not permit.text


# --- Judging ARCA's answers --------------------------------------------------------

def _judge(module, answer, request):
    from app.services.arca.soap import _client
    from app.services.arca.transport import Service

    service_name = Service.WSFEX if module is wsfex else Service.WSFE
    client = _client(service_name)
    operation = "FEXAuthorize" if module is wsfex else "FECAESolicitar"
    binding = client.service._binding
    reply = SimpleNamespace(status_code=answer[0], content=answer[1].encode(), headers={}, encoding="utf-8")
    return module.judge_answer(binding.process_reply(client, binding.get(operation), reply), request)


C_REQUEST = {"FeDetReq": {"FECAEDetRequest": [{"CbteDesde": 1}]}}
E_REQUEST = {"Id": 1, "Cbte_nro": 1}


@pytest.mark.parametrize("answer, verdict", [
    (fe_authorize_answer(1), Verdict.AUTHORIZED),
    (fe_authorize_answer(1, observations=((10236, "Excede el límite de su categoría"),)), Verdict.AUTHORIZED),
    (fe_authorize_answer(1, result="R", observations=((10016, "Fecha"),)), Verdict.REJECTED),
    (fe_refused_answer(600, "No se corresponden token y firma"), Verdict.REJECTED),
    (fe_refused_answer(501, "Error interno de base de datos"), Verdict.UNKNOWN),
    (fe_authorize_answer(2), Verdict.UNKNOWN),  # an answer about another number
])
def test_factura_c_answers(answer, verdict):
    judged = _judge(wsfe, answer, C_REQUEST)
    assert judged.verdict is verdict
    if verdict is Verdict.AUTHORIZED:
        assert judged.cae == CAE and judged.cae_due_date == date(2026, 12, 28)


def test_factura_c_keeps_arcas_observations_and_flags_a_refused_ticket():
    observed = _judge(wsfe, fe_authorize_answer(1, observations=((10236, "Excede"),)), C_REQUEST)
    assert [(o.code, o.message) for o in observed.observations] == [("10236", "Excede")]
    assert _judge(wsfe, fe_refused_answer(600, "token"), C_REQUEST).ticket_refused


@pytest.mark.parametrize("answer, verdict", [
    (fex_authorize_answer(1, 1), Verdict.AUTHORIZED),
    (fex_authorize_answer(1, 1, result="R", observations="21"), Verdict.REJECTED),
    (fex_authorize_answer(1, 1, result="R", error=(1500, "Fecha_cbte")), Verdict.REJECTED),
    (fex_authorize_answer(1, 1, result="R", error=(502, "Transacción activa")), Verdict.UNKNOWN),
    (fex_authorize_answer(2, 1), Verdict.UNKNOWN),  # another request's answer
])
def test_factura_e_answers(answer, verdict):
    assert _judge(wsfex, answer, E_REQUEST).verdict is verdict


# --- The protocol: Factura E --------------------------------------------------------

def test_factura_e_is_issued_once_and_saved_as_a_locked_test_invoice(db_session, arca, storage, issuer, factura_e, clock):
    issued = issue(db_session, arca, storage, factura_e, clock)

    assert len(arca.called("FEXAuthorize")) == 1
    assert issued.state == "authorized" and issued.cae == CAE and issued.cae_due_date == "2026-12-28"
    assert issued.request_id == 1 and issued.number == 1 and issued.sent_at is not None
    invoice = db_session.get(Invoice, issued.invoice_id)
    assert invoice.status == "ISSUED" and invoice.locked_at is not None
    assert invoice.arca_environment == "homologacion"
    assert (invoice.invoice_type, invoice.point_of_sale, invoice.invoice_number) == ("E", "00004", "00004-00000001")
    assert (invoice.currency, invoice.total_original, invoice.fx_rate) == ("USD", USD, Decimal(RATE))
    assert invoice.total_ars == Decimal("5361228.00") and invoice.fx_source == "ARCA"
    assert (invoice.issue_date, invoice.fx_date) == ("2026-12-18", "2026-12-17")  # the rate is the day before's
    assert invoice.client_name == "Acme Inc." and invoice.client_tax_id == "12-3456789"

    body = sent_json(arca, "FEXAuthorize")
    assert "<ns0:Moneda_ctz>1191.3840</ns0:Moneda_ctz>" in body and "<ns0:CanMisMonExt>S</ns0:CanMisMonExt>" in body
    # The rate asked for is the one of the day before the invoice date
    assert "2026-12-17" in arca.called("FEXGetPARAM_Ctz")[-1].body


def test_the_rate_comes_from_the_last_day_with_one(db_session, arca, issuer, factura_e, clock):
    # Monday: Sunday and Saturday have no rate, Friday has
    clock.now = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
    arca.operations["FEXGetPARAM_Ctz"] = lambda: (
        fex_rate_answer("1190.0000", "20261218") if "2026-12-18" in arca.sent[-1].body else fex_rate_answer(None)
    )
    shown = preview(db_session, arca, factura_e, clock, issue_date=date(2026, 12, 21))
    assert (shown.rate, shown.rate_date) == (Decimal("1190.0000"), date(2026, 12, 18))
    assert len(arca.called("FEXGetPARAM_Ctz")) == 3


def test_nothing_secret_is_stored(db_session, arca, storage, issuer, factura_e, clock):
    issued = issue(db_session, arca, storage, factura_e, clock)
    assert TOKEN not in issued.request_json and SIGN not in issued.request_json
    assert json.loads(issued.request_json)["arca"]["Id"] == 1  # the request itself, without Auth
    logged = db_session.scalars(select(ArcaRequestLog).where(ArcaRequestLog.operation == "FEXAuthorize")).one()
    assert TOKEN not in logged.request_body and SIGN not in logged.request_body


def test_a_request_id_is_never_reused(db_session, arca, storage, issuer, factura_e, clock):
    arca.operations["FEXAuthorize"] = fex_authorize_answer(1, 1, result="R", error=(1500, "Fecha_cbte"))
    first = issue(db_session, arca, storage, factura_e, clock)
    assert first.state == "rejected"
    # ARCA still says the last Id is 0, but Tevildo already used 1
    arca.operations["FEXAuthorize"] = fex_authorize_answer(2, 1)
    second = issue(db_session, arca, storage, factura_e, clock)
    assert second.request_id == 2 and second.state == "authorized"


def test_a_rejection_frees_the_sequence(db_session, arca, storage, issuer, factura_e, clock):
    arca.operations["FEXAuthorize"] = fex_authorize_answer(1, 1, result="R", observations="21")
    rejected = issue(db_session, arca, storage, factura_e, clock)
    assert (rejected.state, rejected.error_code, rejected.invoice_id) == ("rejected", "21", None)
    assert service.preview(
        db_session, arca.transport(), CREDENTIALS, service.IssueRequest(factura_e.id, TODAY, USD), clock=clock,
    ).blocked_by is None


def test_a_timeout_is_unknown_and_blocks_the_sequence(db_session, arca, storage, issuer, factura_e, clock):
    arca.operations["FEXAuthorize"] = requests.ReadTimeout()
    unknown = issue(db_session, arca, storage, factura_e, clock)
    assert unknown.state == "unknown" and unknown.error_code == "timeout"
    assert len(arca.called("FEXAuthorize")) == 1  # never retried
    assert arca.called("FEXAuthorize")[0].timeout[1] == 60

    with pytest.raises(service.SequenceBlocked, match="Primero resolvé la factura E 00004-00000001"):
        issue(db_session, arca, storage, factura_e, clock)
    assert len(arca.called("FEXAuthorize")) == 1


def test_an_outdated_preview_sends_nothing(db_session, arca, storage, issuer, factura_e, clock):
    with pytest.raises(service.PreviewOutdated, match="el 1"):
        issue(db_session, arca, storage, factura_e, clock, number=5)
    with pytest.raises(service.PreviewOutdated, match="cotización"):
        issue(db_session, arca, storage, factura_e, clock, rate="1100.0000")
    assert arca.called("FEXAuthorize") == [] and db_session.scalars(select(ArcaIssuance)).all() == []


def test_missing_issuer_data_sends_nothing(db_session, arca, storage, factura_e, clock):
    shown = preview(db_session, arca, factura_e, clock)
    assert shown.missing_issuer_fields == ["razón social", "domicilio comercial", "ingresos brutos", "inicio de actividades"]
    assert shown.issuer_name is None and shown.issuer_address is None
    with pytest.raises(service.IssueRefused, match="Completá en Ajustes"):
        issue(db_session, arca, storage, factura_e, clock)
    assert arca.called("FEXAuthorize") == []


def test_passing_k_needs_an_acknowledgement(db_session, arca, storage, issuer, factura_e, clock, category_version):
    big = Decimal("100000.00")  # × 1191.384 = 119M, over the fixture's K of 110M
    assert preview(db_session, arca, factura_e, clock, amount=big).check.exceeds_k
    with pytest.raises(service.AcknowledgementRequired):
        issue(db_session, arca, storage, factura_e, clock, amount=big)
    assert arca.called("FEXAuthorize") == []
    assert issue(db_session, arca, storage, factura_e, clock, amount=big, ack=True).state == "authorized"


# --- The protocol: Factura C ---------------------------------------------------------

def test_factura_c_is_issued_in_pesos(db_session, arca, storage, issuer, factura_c, clock):
    issued = issue(db_session, arca, storage, factura_c, clock)
    assert issued.state == "authorized" and issued.request_id is None
    assert len(arca.called("FECAESolicitar")) == 1
    invoice = db_session.get(Invoice, issued.invoice_id)
    assert (invoice.currency, invoice.total_original, invoice.total_ars, invoice.fx_rate) == ("ARS", ARS, ARS, 1)
    assert invoice.client_tax_id == CLIENT_CUIT and invoice.invoice_number == "00003-00000001"
    assert arca.called("FEXGetPARAM_Ctz") == []


def test_arcas_observations_are_kept(db_session, arca, storage, issuer, factura_c, clock):
    arca.operations["FECAESolicitar"] = fe_authorize_answer(1, observations=((10236, "Excede su categoría"),))
    issued = issue(db_session, arca, storage, factura_c, clock)
    assert issued.state == "authorized"
    assert json.loads(issued.arca_result_json)["observations"] == [{"code": "10236", "message": "Excede su categoría"}]


def test_a_refused_ticket_is_a_rejection(db_session, arca, storage, issuer, factura_c, clock):
    arca.operations["FECAESolicitar"] = fe_refused_answer(600, "No se corresponden token y firma")
    refused = issue(db_session, arca, storage, factura_c, clock)
    assert refused.state == "rejected" and refused.error_code == "600"


# --- Reading an authorized invoice back ------------------------------------------------------

def _checks(issuance: ArcaIssuance) -> list[dict]:
    return json.loads(issuance.arca_result_json).get("verifications", [])


def verify(db, arca, issuance, clock):
    return service.verify(db, arca.transport(), CREDENTIALS, issuance.id, clock=clock)


def test_an_authorized_factura_e_is_read_back_once(db_session, arca, storage, issuer, factura_e, clock):
    issued = issue(db_session, arca, storage, factura_e, clock)
    assert len(arca.called("FEXGetCMP")) == 1 and len(arca.called("FEXAuthorize")) == 1
    check = service.verification_of(issued)
    assert (check["outcome"], check["differences"]) == ("verified", [])
    assert check["checked_at"] == "2026-12-18T15:00:00" and check["found"]["Cliente"] == "Acme Inc."


def test_an_authorized_factura_c_is_read_back_once(db_session, arca, storage, issuer, factura_c, clock):
    issued = issue(db_session, arca, storage, factura_c, clock)
    assert len(arca.called("FECompConsultar")) == 1
    assert service.verification_of(issued)["outcome"] == "verified"
    invoice = db_session.get(Invoice, issued.invoice_id)
    assert invoice.fx_date == invoice.issue_date == "2026-12-18"  # pesos: no rate of another day


@pytest.mark.parametrize("found, difference", [
    (fex_cmp_answer(1, 1, "4600", "1191.384"), {"field": "total", "sent": "4500", "found": "4600"}),
    (fex_cmp_answer(1, 1, "4500", "1200"), {"field": "rate", "sent": "1191.384", "found": "1200"}),
    (fex_cmp_answer(1, 1, "4500", "1191.384", date="20261217"),
     {"field": "issue_date", "sent": "2026-12-18", "found": "2026-12-17"}),
    (fex_cmp_answer(1, 1, "4500", "1191.384", client="Otra SA"),
     {"field": "client_name", "sent": "Acme Inc.", "found": "Otra SA"}),
    (fex_cmp_answer(1, 1, "4500", "1191.384", tax_id="98-7654321"),
     {"field": "client_tax_id", "sent": "12-3456789", "found": "98-7654321"}),
    (fex_cmp_answer(1, 1, "4500", "1191.384", cae="70000000000000"),
     {"field": "cae", "sent": CAE, "found": "70000000000000"}),
])
def test_a_difference_with_arca_is_shown_and_changes_nothing(
    db_session, arca, storage, issuer, factura_e, clock, found, difference
):
    arca.operations["FEXGetCMP"] = found
    issued = issue(db_session, arca, storage, factura_e, clock)
    check = service.verification_of(issued)
    assert (check["outcome"], check["differences"]) == ("mismatch", [difference])
    # The invoice is the one ARCA authorized: reading it back never edits or removes it
    assert issued.state == "authorized" and issued.cae == CAE
    assert db_session.get(Invoice, issued.invoice_id).total_original == USD


def test_a_factura_c_for_another_client_is_a_difference(db_session, arca, storage, issuer, factura_c, clock):
    arca.operations["FECompConsultar"] = fe_consult_answer(1, "160000", doc_number=20222222223)
    check = service.verification_of(issue(db_session, arca, storage, factura_c, clock))
    assert check["outcome"] == "mismatch"
    assert check["differences"] == [{"field": "doc_number", "sent": CLIENT_CUIT, "found": "20222222223"}]


def test_an_invoice_arca_does_not_show_is_a_difference(db_session, arca, storage, issuer, factura_e, clock):
    arca.operations["FEXGetCMP"] = fex_cmp_not_found()
    check = service.verification_of(issue(db_session, arca, storage, factura_e, clock))
    assert (check["outcome"], check["found"], check["differences"]) == ("mismatch", None, [])


def test_a_failed_read_back_keeps_the_invoice_and_can_be_repeated(db_session, arca, storage, issuer, factura_e, clock):
    arca.operations["FEXGetCMP"] = requests.ReadTimeout()
    issued = issue(db_session, arca, storage, factura_e, clock)
    assert issued.state == "authorized" and issued.invoice_id is not None
    assert service.verification_of(issued)["outcome"] == "failed"

    arca.operations["FEXGetCMP"] = fex_cmp_answer(1, 1, "4500", "1191.384")
    clock.advance(minutes=5)
    again = verify(db_session, arca, issued, clock)
    assert service.verification_of(again)["outcome"] == "verified"
    assert [check["outcome"] for check in _checks(again)] == ["failed", "verified"]  # every read is kept
    assert len(arca.called("FEXAuthorize")) == 1  # verifying only reads


def test_a_difference_stays_flagged_until_arca_shows_the_same_invoice(db_session, arca, storage, issuer, factura_e, clock):
    """A read-back ARCA doesn't answer says nothing: it must not hide what the last answer showed."""
    arca.operations["FEXGetCMP"] = fex_cmp_answer(1, 1, "4600", "1191.384")
    issued = issue(db_session, arca, storage, factura_e, clock)
    first = service.verification_of(issued)
    assert first["outcome"] == "mismatch" and "retry_failed_at" not in first

    arca.operations["FEXGetCMP"] = requests.ReadTimeout()
    clock.advance(minutes=5)
    unanswered = service.verification_of(verify(db_session, arca, issued, clock))
    assert (unanswered["outcome"], unanswered["checked_at"]) == ("mismatch", first["checked_at"])
    assert unanswered["differences"] == first["differences"]
    assert unanswered["retry_failed_at"] > first["checked_at"]

    arca.operations["FEXGetCMP"] = fex_cmp_answer(1, 1, "4500", "1191.384")
    clock.advance(minutes=5)
    answered = verify(db_session, arca, issued, clock)
    assert service.verification_of(answered)["outcome"] == "verified"
    assert "retry_failed_at" not in service.verification_of(answered)
    assert [check["outcome"] for check in _checks(answered)] == ["mismatch", "failed", "verified"]

    # The same the other way: a verified invoice stays verified when ARCA is silent later
    arca.operations["FEXGetCMP"] = requests.ReadTimeout()
    clock.advance(minutes=5)
    silent = service.verification_of(verify(db_session, arca, issued, clock))
    assert silent["outcome"] == "verified" and silent["retry_failed_at"]


def test_only_an_authorized_invoice_is_read_back(db_session, arca, storage, issuer, factura_c, clock):
    arca.operations["FECAESolicitar"] = fe_authorize_answer(1, result="R", observations=((10015, "DocNro inválido"),))
    rejected = issue(db_session, arca, storage, factura_c, clock)
    assert rejected.state == "rejected" and service.verification_of(rejected) is None
    with pytest.raises(service.NotResolvable, match="autorizó"):
        verify(db_session, arca, rejected, clock)
    with pytest.raises(service.NotFound):
        service.verify(db_session, arca.transport(), CREDENTIALS, "nope", clock=clock)
    assert arca.called("FECompConsultar") == []


def test_resolving_an_unknown_result_is_also_its_read_back(db_session, arca, storage, issuer, factura_e, clock):
    arca.operations["FEXAuthorize"] = requests.ReadTimeout()
    unknown = issue(db_session, arca, storage, factura_e, clock)
    assert unknown.state == "unknown" and arca.called("FEXGetCMP") == []  # nothing is read back yet
    clock.advance(minutes=3)
    arca.operations |= {"FEXGetLast_CMP": wsfex_answer(1), "FEXGetLast_ID": fex_last_id_answer(1)}
    resolved = service.resolve(db_session, arca.transport(), CREDENTIALS, storage, unknown.id, clock=clock)
    assert resolved.state == "authorized" and len(arca.called("FEXGetCMP")) == 1
    assert service.verification_of(resolved)["outcome"] == "verified"


# --- Resolving ---------------------------------------------------------------------------

@pytest.fixture
def unknown_c(db_session, arca, storage, issuer, factura_c, clock) -> ArcaIssuance:
    arca.operations["FECAESolicitar"] = requests.ConnectionError()
    issued = issue(db_session, arca, storage, factura_c, clock)
    assert issued.state == "unknown"
    clock.advance(minutes=3)
    return issued


@pytest.fixture
def unknown_e(db_session, arca, storage, issuer, factura_e, clock) -> ArcaIssuance:
    arca.operations["FEXAuthorize"] = requests.ReadTimeout()
    issued = issue(db_session, arca, storage, factura_e, clock)
    clock.advance(minutes=3)
    return issued


def resolve(db, arca, storage, issuance, clock):
    return service.resolve(db, arca.transport(), CREDENTIALS, storage, issuance.id, clock=clock)


def test_resolving_too_soon_is_refused(db_session, arca, storage, issuer, factura_c, clock):
    arca.operations["FECAESolicitar"] = requests.ConnectionError()
    issued = issue(db_session, arca, storage, factura_c, clock)
    clock.advance(seconds=90)
    with pytest.raises(service.NotResolvable, match="Esperá"):
        resolve(db_session, arca, storage, issued, clock)
    assert arca.called("FECompConsultar") == []


def test_found_and_identical_is_authorized(db_session, arca, storage, unknown_c, clock):
    arca.operations["FECompConsultar"] = fe_consult_answer(1, "160000.00")
    arca.operations["FECompUltimoAutorizado"] = wsfe_answer(1)
    resolved = resolve(db_session, arca, storage, unknown_c, clock)
    assert resolved.state == "authorized" and resolved.cae == CAE and resolved.invoice_id is not None
    assert len(arca.called("FECAESolicitar")) == 1  # asked, never resent


def test_found_and_identical_factura_e_is_authorized(db_session, arca, storage, unknown_e, clock):
    arca.operations["FEXGetCMP"] = fex_cmp_answer(1, 1, "4500", "1191.384")
    arca.operations["FEXGetLast_CMP"] = wsfex_answer(1)
    arca.operations["FEXGetLast_ID"] = fex_last_id_answer(1)
    resolved = resolve(db_session, arca, storage, unknown_e, clock)
    assert resolved.state == "authorized" and resolved.invoice_id is not None
    assert json.loads(resolved.arca_result_json)["resolutions"][0]["last_request_id"] == 1


def test_not_found_frees_the_number(db_session, arca, storage, unknown_c, clock):
    arca.operations["FECompConsultar"] = fe_consult_not_found()
    resolved = resolve(db_session, arca, storage, unknown_c, clock)
    assert resolved.state == "not_issued" and resolved.error_code == "not_found" and resolved.invoice_id is None


def test_factura_e_not_found_frees_the_number_even_if_the_id_was_used(db_session, arca, storage, unknown_e, clock):
    arca.operations["FEXGetCMP"] = fex_cmp_not_found()
    arca.operations["FEXGetLast_ID"] = fex_last_id_answer(1)  # a refused request also uses its Id
    assert resolve(db_session, arca, storage, unknown_e, clock).state == "not_issued"


@pytest.mark.parametrize("consult, last", [
    (fe_consult_answer(1, "999.00"), 1),  # another invoice with our number
    (fe_consult_not_found(), 1),  # the number is used, but ARCA can't find it
])
def test_anything_else_is_a_conflict_for_a_person(db_session, arca, storage, unknown_c, clock, consult, last):
    arca.operations["FECompConsultar"] = consult
    arca.operations["FECompUltimoAutorizado"] = wsfe_answer(last)
    conflict = resolve(db_session, arca, storage, unknown_c, clock)
    assert conflict.state == "conflict" and conflict.invoice_id is None
    with pytest.raises(service.SequenceBlocked):
        issue(db_session, arca, storage, db_session.get(InvoiceTemplate, conflict.template_id), clock)

    with pytest.raises(service.IssueRefused):
        service.dismiss(db_session, conflict.id, "corto")
    dismissed = service.dismiss(db_session, conflict.id, "Es una factura emitida desde la web de ARCA.", clock=clock)
    assert dismissed.state == "not_issued" and dismissed.resolution_note.startswith("Es una factura")


def test_arca_still_unreachable_leaves_it_unknown(db_session, arca, storage, unknown_c, clock):
    arca.operations["FECompConsultar"] = requests.ConnectionError()
    with pytest.raises(ArcaUnavailable):
        resolve(db_session, arca, storage, unknown_c, clock)
    db_session.refresh(unknown_c)
    assert unknown_c.state == "unknown"


def test_a_pending_row_that_was_never_sent_is_not_issued_without_asking(db_session, arca, storage, issuer, clock):
    row = _pending(db_session, created_at=NOW.replace(tzinfo=None))
    clock.advance(minutes=3)
    resolved = resolve(db_session, arca, storage, row, clock)
    assert resolved.state == "not_issued" and resolved.error_code == "not_sent"
    assert arca.sent == []
    # The sender can't claim it any more: it sends only after winning this change
    assert not service._transition(
        db_session, row.id, ("pending",), ArcaIssuance.sent_at.is_(None), sent_at=NOW.replace(tzinfo=None)
    )


def _pending(db, **values) -> ArcaIssuance:
    row = ArcaIssuance(
        id=str(uuid.uuid4()), environment="homologacion", invoice_type="C", point_of_sale=3, number=1,
        request_json=json.dumps({"arca": {}, "printed": {}}), state="pending", **values,
    )
    db.add(row)
    db.commit()
    return row


def test_one_unresolved_issuance_per_sequence_is_enforced_by_the_database(db_session):
    _pending(db_session, created_at=NOW.replace(tzinfo=None))
    with pytest.raises(IntegrityError):
        _pending(db_session, created_at=NOW.replace(tzinfo=None))


# --- After the CAE --------------------------------------------------------------------------

class BrokenStorage(LocalStorage):
    def put(self, key, data, content_type):
        raise StorageError("disk full")

    def exists(self, key):
        return False


def test_a_failed_pdf_keeps_the_authorization_and_can_be_completed(db_session, arca, storage, issuer, factura_c, clock, tmp_path):
    issued = issue(db_session, arca, BrokenStorage(tmp_path / "broken"), factura_c, clock)
    assert issued.state == "authorized" and issued.cae == CAE and issued.invoice_id is None

    completed = service.complete(db_session, storage, issued.id, clock=clock)
    assert completed.invoice_id is not None
    again = service.complete(db_session, storage, issued.id, clock=clock)
    assert again.invoice_id == completed.invoice_id
    assert len(db_session.scalars(select(Invoice)).all()) == 1


def test_the_pdf_is_rebuilt_identically_and_an_earlier_copy_is_kept(db_session, arca, storage, issuer, factura_c, clock):
    issued = issue(db_session, arca, storage, factura_c, clock)
    stored = db_session.get(StoredFile, db_session.get(Invoice, issued.invoice_id).stored_file_id)
    assert stored.relative_path == f"invoices/2026/12/{issued.id}.pdf"
    assert render_invoice(service._printed_document(issued)) == read_verified(storage, stored)


# --- Production is refused -----------------------------------------------------------------

def test_production_is_refused_before_anything_happens(db_session, arca, storage, issuer, factura_c, clock):
    with pytest.raises(ProductionRefused):
        service.issue(
            db_session, arca.transport(), CREDENTIALS, storage, service.IssueRequest(factura_c.id, TODAY, ARS),
            expected_number=1, expected_rate=None, acknowledge_k=False, clock=clock,
            environment=Environment.PRODUCCION,
        )
    with pytest.raises(ProductionRefused):
        service.preview(
            db_session, arca.transport(), CREDENTIALS, service.IssueRequest(factura_c.id, TODAY, ARS),
            clock=clock, environment=Environment.PRODUCCION,
        )
    assert arca.sent == [] and db_session.scalars(select(ArcaIssuance)).all() == []


@pytest.mark.parametrize("module", [wsfe, wsfex])
def test_the_request_senders_refuse_production_themselves(arca, module):
    from app.services.arca.wsaa import AccessTicket

    ticket = AccessTicket(TOKEN, SIGN, NOW.replace(tzinfo=None), (NOW + timedelta(hours=12)).replace(tzinfo=None))
    with pytest.raises(ProductionRefused):
        module.authorize(arca.transport(), Environment.PRODUCCION, ticket, CUIT, {}, lambda call: None)
    assert arca.sent == []


def test_a_production_issuance_is_never_resolved(db_session, arca, storage, clock):
    row = _pending(db_session, created_at=NOW.replace(tzinfo=None), sent_at=NOW.replace(tzinfo=None))
    db_session.execute(
        ArcaIssuance.__table__.update().where(ArcaIssuance.id == row.id).values(environment="produccion")
    )
    db_session.commit()
    clock.advance(minutes=3)
    with pytest.raises(ProductionRefused):
        resolve(db_session, arca, storage, row, clock)
    assert arca.sent == []


def test_a_production_issuance_is_never_read_back(db_session, arca, storage, issuer, factura_c, clock):
    issued = issue(db_session, arca, storage, factura_c, clock)
    db_session.execute(
        ArcaIssuance.__table__.update().where(ArcaIssuance.id == issued.id).values(environment="produccion")
    )
    db_session.commit()
    db_session.refresh(issued)
    asked = len(arca.sent)
    with pytest.raises(ProductionRefused):
        verify(db_session, arca, issued, clock)
    assert len(arca.sent) == asked and len(_checks(issued)) == 1


# --- The PDF and the QR ---------------------------------------------------------------------

def _document(**changes) -> InvoiceDocument:
    values = dict(
        is_test=True, invoice_type="C", point_of_sale=3, number=8, issue_date=TODAY, issuer_name="Ana Pérez",
        issuer_cuit=CUIT, issuer_address="Av. Siempreviva 742", gross_income_id="901-123456-7",
        activity_start=date(2026, 2, 1), client_name="Enyare SA", client_address=None, client_id_label="CUIT",
        client_id=CLIENT_CUIT, client_iva_condition="IVA Responsable Inscripto", client_country=None,
        payment_method=None, description="Agenda online", service_from=date(2026, 11, 1),
        service_to=date(2026, 11, 30), payment_due=date(2027, 1, 17), currency="ARS", total=ARS, rate=Decimal(1),
        total_ars=ARS, language=None, notes=None, cae=CAE, cae_due_date=date(2026, 12, 28), qr_doc_type=80,
        qr_doc_number=int(CLIENT_CUIT),
    )
    return InvoiceDocument(**(values | changes))


def test_qr_follows_arcas_specification():
    doc = _document()
    assert qr_payload(doc) == (
        '{"ver":1,"fecha":"2026-12-18","cuit":20123456786,"ptoVta":3,"tipoCmp":11,"nroCmp":8,'
        '"importe":160000,"moneda":"PES","ctz":1,"tipoDocRec":80,"nroDocRec":20111111112,'
        '"tipoCodAut":"E","codAut":76123456789012}'
    )
    url = qr_url(doc)
    assert url.startswith("https://www.arca.gob.ar/fe/qr/?p=")
    assert json.loads(base64.b64decode(url.split("?p=")[1])) == json.loads(qr_payload(doc))


def test_qr_of_a_factura_e_has_the_rate_and_no_document():
    payload = json.loads(qr_payload(_document(
        invoice_type="E", currency="USD", total=Decimal("4500.50"), rate=Decimal("1191.384012"),
        qr_doc_type=None, qr_doc_number=None,
    )))
    assert payload["tipoCmp"] == 19 and payload["moneda"] == "DOL"
    assert payload["importe"] == 4500.5 and payload["ctz"] == 1191.384012
    assert "tipoDocRec" not in payload and "nroDocRec" not in payload


def _pdf_text(pdf: bytes) -> tuple[str, int]:
    """The page as lines of text (labels sit over or beside their values), and how many rectangles it has."""
    with pdfplumber.open(io.BytesIO(pdf)) as document:
        page = document.pages[0]
        return page.extract_text(), len(page.rects)


def _watermark(pdf: bytes) -> str:
    """The text drawn at an angle across the page."""
    with pdfplumber.open(io.BytesIO(pdf)) as document:
        return "".join(char["text"] for char in document.pages[0].chars if char["matrix"][1] != 0)


def test_the_pdf_reads_back():
    text, rects = _pdf_text(render_invoice(_document()))
    for expected in (
        "COMPROBANTE DE PRUEBA – SIN VALIDEZ FISCAL", "FACTURA", "COD. 011", "Punto de venta Comp. Nro",
        "00003 00000008", "Enyare SA", "CUIT 20111111112", "Importe total", "$ 160.000,00", "CAE N°", CAE,
        "Fecha de vto. de CAE", "28/12/2026", "Período facturado desde hasta Fecha de vto. para el pago",
        "01/11/2026 30/11/2026 17/01/2027", "Ingresos Brutos 901-123456-7",
    ):
        assert expected in text, expected
    assert rects > 100  # the QR's modules


def test_the_pdf_is_deterministic_and_marks_only_test_invoices():
    assert render_invoice(_document()) == render_invoice(_document())
    assert _watermark(render_invoice(_document())) == "SIN VALIDEZ FISCAL"
    real = render_invoice(_document(is_test=False))
    assert "SIN VALIDEZ FISCAL" not in _pdf_text(real)[0] and _watermark(real) == ""


def test_an_english_factura_e_pdf():
    text, _ = _pdf_text(render_invoice(_document(
        invoice_type="E", language=2, currency="USD", total=USD, rate=Decimal(RATE), total_ars=Decimal("5361228.00"),
        client_id_label="Tax ID", client_id="12-3456789", client_country="ESTADOS UNIDOS",
        client_iva_condition=None, payment_method="Transferencia bancaria", qr_doc_type=None, qr_doc_number=None,
    )))
    assert "INVOICE" in text and "Total" in text and "USD 4.500,00" in text and "$ 5.361.228,00" in text
    assert "Tax ID 12-3456789" in text and "Exchange rate 1.191,384000" in text


# --- The Monotributo projection ------------------------------------------------------------------

def _table(limit_k: str = "100000000") -> CategoryTable:
    limits = {letter: Decimal(limit_k) * (i + 1) / 11 for i, letter in enumerate("ABCDEFGHIJK")}
    return CategoryTable("test", date(2025, 1, 1), limits)


PROFILE = Profile("Ana", "C", "services", date(2025, 1, 1))


_RECORD_IDS = count(1)


def _invoice(issue_date: str, total: str, locked: bool = True):
    return SimpleNamespace(
        id=f"inv-{next(_RECORD_IDS)}", issue_date=issue_date, total_ars=Decimal(total), invoice_number=None,
        locked_at=NOW.replace(tzinfo=None) if locked else None,
        document_kind="invoice", cancels_invoice_id=None,
    )


def test_projection_below_k():
    check = check_issue(TODAY, PROFILE, [_invoice("2026-06-01", "10000000")], [_table()], TODAY, Decimal("5000000"), NOW)
    assert check.judged and not check.exceeds_k
    assert (check.total_before, check.total_after) == (Decimal("10000000"), Decimal("15000000"))
    assert check.percent_after == Decimal("15.00") and check.level_after == "safe"


def test_projection_says_what_is_left():
    check = check_issue(TODAY, PROFILE, [_invoice("2026-06-01", "10000000")], [_table()], TODAY, Decimal("5000000"), NOW)
    assert check.left_to_k == Decimal("85000000.00")
    # 15 M projects B (limit 100 M × 2 / 11): what is left before it projects C, rounded down
    assert check.category_after == "B" and check.category_left == Decimal("3181818.18")


def test_projection_ignores_a_credit_note_until_it_is_locked():
    sale = _invoice("2026-06-01", "60000000")
    note = SimpleNamespace(
        id="nc-1", issue_date="2026-06-02", total_ars=sale.total_ars, invoice_number=None, locked_at=None,
        document_kind="credit_note", cancels_invoice_id=sale.id,
    )
    # Unlocked: counting it as locked (like pending invoices) would hide 60 M of income
    waiting = check_issue(TODAY, PROFILE, [sale, note], [_table()], TODAY, Decimal("5000000"), NOW)
    assert (waiting.total_before, waiting.total_after) == (Decimal("60000000"), Decimal("65000000"))
    note.locked_at = NOW.replace(tzinfo=None)
    locked = check_issue(TODAY, PROFILE, [sale, note], [_table()], TODAY, Decimal("5000000"), NOW)
    assert (locked.total_before, locked.total_after) == (Decimal(0), Decimal("5000000"))


def test_projection_counts_pending_invoices_pessimistically():
    invoices = [_invoice("2026-06-01", "60000000"), _invoice("2026-07-01", "39000000", locked=False)]
    check = check_issue(TODAY, PROFILE, invoices, [_table()], TODAY, Decimal("2000000"), NOW)
    assert check.exceeds_k and check.level_after == "danger"
    assert check.left_to_k == Decimal("-1000000.00") and check.category_left is None  # over K: nothing left


def test_projection_reaching_k_exactly_is_not_passing_it():
    check = check_issue(TODAY, PROFILE, [_invoice("2026-06-01", "99000000")], [_table()], TODAY, Decimal("1000000"), NOW)
    assert not check.exceeds_k and check.percent_after == Decimal("100.00")


def test_projection_shows_the_category_moving_up():
    check = check_issue(TODAY, PROFILE, [_invoice("2026-08-01", "9000000")], [_table()], TODAY, Decimal("5000000"), NOW)
    assert (check.category_before, check.category_after) == ("A", "B")
    # The ladder: the recategorization total on the table, without and with the invoice
    assert check.ladder.limits == _table().limits and not check.ladder.annualized
    assert (check.ladder.total_before, check.ladder.total_after) == (Decimal("9000000"), Decimal("14000000"))


def test_ladder_uses_the_annualized_total():
    started_in_july = Profile("Ana", "C", "services", date(2026, 7, 1))
    check = check_issue(
        TODAY, started_in_july, [_invoice("2026-08-01", "3000000")], [_table()], TODAY, Decimal("1000000"), NOW
    )
    # 6 months of activity: every peso counts double against the annual limits
    assert check.ladder.annualized
    assert (check.ladder.total_before, check.ladder.total_after) == (Decimal("6000000"), Decimal("8000000"))


def test_projection_without_category_tables_isnt_judged():
    check = check_issue(TODAY, PROFILE, [], [], TODAY, Decimal("5000000"), NOW)
    assert not check.judged and not check.exceeds_k and check.percent_after is None
    assert check.left_to_k is None and check.category_left is None and check.ladder is None


# --- The API ----------------------------------------------------------------------------------------

@pytest.fixture
def issuance_api(client, arca, monkeypatch):
    monkeypatch.setattr(settings, "arca_enabled", True)
    monkeypatch.setattr(settings, "arca_cuit", CUIT)
    monkeypatch.setattr(settings, "arca_cert_b64", SecretStr(cert_b64(CREDENTIALS.certificate)))
    monkeypatch.setattr(settings, "arca_key_b64", SecretStr(key_b64()))
    monkeypatch.setattr(service, "argentina_today", lambda now=None: TODAY)
    app.dependency_overrides[get_arca_transport] = arca.transport
    yield client
    app.dependency_overrides.pop(get_arca_transport, None)


def test_api_preview_issue_list_and_pdf(issuance_api, arca, issuer, factura_e):
    body = {"template_id": factura_e.id, "issue_date": "2026-12-18", "amount": "4500.00"}
    shown = issuance_api.post("/api/issuance/preview", json=body)
    assert shown.status_code == 200, shown.text
    shown = shown.json()
    assert (shown["number_text"], shown["rate"], shown["rate_date"]) == ("00004-00000001", RATE, "2026-12-17")
    assert shown["total_ars"] == "5361228.00" and shown["is_test"] and shown["blocked_by"] is None
    assert shown["service_from"] == "2026-11-01" and shown["payment_due"] == "2027-01-17"
    assert (shown["issuer_name"], shown["issuer_address"]) == ("Ana Pérez", "Av. Siempreviva 742, CABA")
    assert (shown["client_id_label"], shown["client_id"]) == ("Tax ID", "12-3456789")
    assert shown["client_country"] == "ESTADOS UNIDOS" and shown["client_iva_condition"] is None
    assert shown["payment_method"] == "Transferencia bancaria"
    assert arca.called("FEXAuthorize") == []

    issued = issuance_api.post("/api/issuance", json=body | {"expected_number": 1, "expected_rate": shown["rate"]})
    assert issued.status_code == 200, issued.text
    issued = issued.json()
    assert issued["state"] == "authorized" and issued["cae"] == CAE and not issued["pdf_missing"]
    assert issued["resolve_after"] is None and issued["conflict"] is None  # nothing left to resolve
    assert [row["id"] for row in issuance_api.get("/api/issuance").json()] == [issued["id"]]
    assert issuance_api.get(f"/api/issuance/{issued['id']}").json()["number_text"] == "00004-00000001"

    pdf = issuance_api.get(f"/api/invoices/{issued['invoice_id']}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    invoice = issuance_api.get(f"/api/invoices/{issued['invoice_id']}").json()
    assert invoice["status"] == "ISSUED" and invoice["fx_source"] == "ARCA" and invoice["locked_at"]
    # The invoice says where it came from: the test environment, and ARCA's authorization
    assert (invoice["point_of_sale"], invoice["arca_environment"]) == ("00004", "homologacion")
    assert invoice["issuance"] == {"id": issued["id"], "cae": CAE, "cae_due_date": "2026-12-28"}
    (listed,) = issuance_api.get("/api/invoices").json()["invoices"]
    assert listed["arca_environment"] == "homologacion" and listed["issuance"]["id"] == issued["id"]


def test_api_shows_the_read_back_and_repeats_it(issuance_api, arca, issuer, factura_e):
    body = {"template_id": factura_e.id, "issue_date": "2026-12-18", "amount": "4500.00"}
    arca.operations["FEXGetCMP"] = requests.ReadTimeout()
    issued = issuance_api.post("/api/issuance", json=body | {"expected_number": 1, "expected_rate": RATE}).json()
    assert issued["state"] == "authorized" and issued["invoice_id"]  # issued, whatever the read-back says
    assert (issued["verification"]["outcome"], issued["verification"]["found"]) == ("failed", False)

    arca.operations["FEXGetCMP"] = fex_cmp_answer(1, 1, "4600", "1191.384")
    different = issuance_api.post(f"/api/issuance/{issued['id']}/verify")
    assert different.status_code == 200, different.text
    check = different.json()["verification"]
    assert (check["outcome"], check["found"]) == ("mismatch", True)
    assert check["differences"] == [{"field": "total", "sent": "4500", "found": "4600"}]
    assert check["checked_at"].endswith("Z")

    arca.operations["FEXGetCMP"] = fex_cmp_answer(1, 1, "4500", "1191.384")
    arca.operations["FEXGetCMP"] = requests.ReadTimeout()
    unanswered = issuance_api.post(f"/api/issuance/{issued['id']}/verify").json()["verification"]
    assert unanswered | {"retry_failed_at": None} == check  # the difference is still what is shown
    assert unanswered["retry_failed_at"].endswith("Z")

    arca.operations["FEXGetCMP"] = fex_cmp_answer(1, 1, "4500", "1191.384")
    verified = issuance_api.post(f"/api/issuance/{issued['id']}/verify").json()["verification"]
    assert (verified["outcome"], verified["found"], verified["differences"]) == ("verified", True, [])
    assert verified["retry_failed_at"] is None
    assert issuance_api.get(f"/api/issuance/{issued['id']}").json()["verification"] == verified
    assert issuance_api.post("/api/issuance/nope/verify").status_code == 404
    assert len(arca.called("FEXAuthorize")) == 1


def test_api_preview_says_what_is_left(issuance_api, issuer, factura_c, category_version):
    body = {"template_id": factura_c.id, "issue_date": "2026-12-18", "amount": "160000.00"}
    shown = issuance_api.post("/api/issuance/preview", json=body).json()
    # A Factura C names its client by document and IVA condition
    assert (shown["client_id_label"], shown["client_id"]) == ("CUIT", CLIENT_CUIT)
    assert shown["client_iva_condition"] == "IVA Responsable Inscripto"
    assert shown["client_country"] is None and shown["payment_method"] is None
    check = shown["check"]
    assert check["judged"] and Decimal(check["left_to_k"]) == Decimal(check["limit_k"]) - Decimal("160000.00")
    assert check["category_after"] and Decimal(check["category_left"]) > 0
    ladder = check["ladder"]
    assert [step["letter"] for step in ladder["steps"]] == list("ABCDEFGHIJK")
    assert ladder["steps"][-1]["limit"] == f"{Decimal(check['limit_k']):.2f}"
    # The issuer started in February: 11 months of activity, so the total is annualized (× 12 / 11)
    assert ladder["annualized"] and (ladder["total_before"], ladder["total_after"]) == ("0.00", "174545.45")


def test_api_reports_why_nothing_was_sent(issuance_api, arca, issuer, factura_e):
    body = {"template_id": factura_e.id, "issue_date": "2026-12-18", "amount": "4500.00"}
    resp = issuance_api.post("/api/issuance", json=body | {"expected_number": 9, "expected_rate": RATE})
    assert resp.status_code == 409 and "Revisá la vista previa" in resp.json()["detail"]
    resp = issuance_api.post("/api/issuance/preview", json=body | {"issue_date": "2026-12-25"})
    assert resp.status_code == 422 and "posterior a hoy" in resp.json()["detail"]
    assert arca.called("FEXAuthorize") == []


def test_api_unresolved_issuances_come_first(issuance_api, arca, db_session, issuer, factura_c):
    body = {"template_id": factura_c.id, "issue_date": "2026-12-18", "amount": "160000.00", "expected_number": 1}
    arca.operations["FECAESolicitar"] = fe_authorize_answer(1, result="R", observations=((10016, "Fecha"),))
    assert issuance_api.post("/api/issuance", json=body).json()["state"] == "rejected"
    arca.operations["FECAESolicitar"] = requests.ConnectionError()
    unknown = issuance_api.post("/api/issuance", json=body).json()
    assert unknown["state"] == "unknown" and unknown["unresolved"]
    states = [row["state"] for row in issuance_api.get("/api/issuance").json()]
    assert states == ["unknown", "rejected"]
    resp = issuance_api.post(f"/api/issuance/{unknown['id']}/resolve")
    assert resp.status_code == 409 and "Esperá" in resp.json()["detail"]
    # The response says from when asking is accepted, so the UI can count down to it
    sent_at, resolve_after = (datetime.fromisoformat(unknown[key].rstrip("Z")) for key in ("sent_at", "resolve_after"))
    assert resolve_after - sent_at == service.RESOLVE_WAIT


def test_api_shows_both_sides_of_a_conflict_until_it_is_dismissed(issuance_api, arca, issuer, factura_c, monkeypatch):
    monkeypatch.setattr(service, "RESOLVE_WAIT", timedelta(0))
    body = {"template_id": factura_c.id, "issue_date": "2026-12-18", "amount": "160000.00", "expected_number": 1}
    arca.operations["FECAESolicitar"] = requests.ConnectionError()
    unknown = issuance_api.post("/api/issuance", json=body).json()
    assert unknown["state"] == "unknown" and unknown["conflict"] is None

    arca.operations["FECompConsultar"] = fe_consult_answer(1, "999.00")  # another invoice with our number
    arca.operations["FECompUltimoAutorizado"] = wsfe_answer(1)
    conflict = issuance_api.post(f"/api/issuance/{unknown['id']}/resolve").json()
    assert conflict["state"] == "conflict" and conflict["unresolved"] and conflict["resolve_after"]
    sides = conflict["conflict"]
    assert (sides["sent"]["total"], sides["found"]["total"], sides["last_number"]) == ("160000", "999", 1)
    assert sides["sent"].keys() == sides["found"].keys()

    resp = issuance_api.post(f"/api/issuance/{unknown['id']}/dismiss", json={"note": "corto"})
    assert resp.status_code == 422
    dismissed = issuance_api.post(
        f"/api/issuance/{unknown['id']}/dismiss", json={"note": "Es una factura emitida desde la web de ARCA."},
    ).json()
    assert dismissed["state"] == "not_issued" and dismissed["conflict"] is None and dismissed["resolve_after"] is None
    assert dismissed["resolution_note"].startswith("Es una factura")


def test_a_number_arca_used_without_an_invoice_is_a_conflict_with_nothing_found(
    db_session, arca, storage, unknown_c, clock,
):
    arca.operations["FECompConsultar"] = fe_consult_not_found()
    arca.operations["FECompUltimoAutorizado"] = wsfe_answer(1)
    conflict = service.conflict_of(resolve(db_session, arca, storage, unknown_c, clock))
    assert conflict.found is None and conflict.last_number == 1 and conflict.sent["total"] == "160000"


def test_api_needs_arca_enabled_and_a_certificate(client, arca, issuer, factura_c, monkeypatch):
    app.dependency_overrides[get_arca_transport] = arca.transport
    try:
        body = {"template_id": factura_c.id, "issue_date": "2026-12-18", "amount": "1.00"}
        assert client.post("/api/issuance/preview", json=body).status_code == 503  # ARCA off in tests
        monkeypatch.setattr(settings, "arca_enabled", True)
        resp = client.post("/api/issuance/preview", json=body)
        assert resp.status_code == 503 and "certificado" in resp.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_arca_transport, None)
    assert arca.sent == []


@pytest.mark.parametrize("change", [
    {"amount": "0"}, {"amount": "1.001"}, {"amount": "99999999999.00"}, {"issue_date": "18/12/2026"},
    {"expected_number": 0}, {"expected_rate": "1.1234567"}, {"extra": 1},
])
def test_api_validates_the_body(issuance_api, arca, factura_e, change):
    body = {"template_id": factura_e.id, "issue_date": "2026-12-18", "amount": "4500.00", "expected_number": 1}
    assert issuance_api.post("/api/issuance", json=body | change).status_code == 422
    assert arca.sent == []


def test_issuances_are_in_the_backup(issuance_api, arca, issuer, factura_c):
    body = {"template_id": factura_c.id, "issue_date": "2026-12-18", "amount": "160000.00", "expected_number": 1}
    issued = issuance_api.post("/api/issuance", json=body).json()
    resp = issuance_api.get("/api/reports/backup")
    assert resp.status_code == 200, resp.text
    with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
        issuances = json.loads(archive.read("data/arca_issuances.json"))
        invoices = json.loads(archive.read("data/invoices.json"))
    assert [(i["id"], i["state"], i["cae"]) for i in issuances] == [(issued["id"], "authorized", CAE)]
    assert json.loads(issuances[0]["request_json"])["arca"]["FeCabReq"]["PtoVta"] == 3
    assert [(i["status"], i["fx_source"], i["arca_environment"]) for i in invoices] == [("ISSUED", "ARCA", "homologacion")]
