"""
Issuing credit notes through ARCA (services/arca/credit_note.py, the credit
note requests of wsfe and wsfex, the credit note's PDF, /api/issuance/credit-note).
ARCA is the fake transport of arca_fakes.py: nothing here reaches the network,
and nothing is ever issued.
"""
import json
import uuid
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pdfplumber
import pytest
import requests
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import ArcaIssuance, Invoice, StoredFile
from app.models.invoice import CREDIT_NOTE, INVOICE
from app.services import invoice_pdf
from app.services.arca import credit_note, wsfe, wsfex
from app.services.arca import issuance as service
from app.services.arca.environment import ProductionRefused
from app.services.arca.transport import Environment, Service
from app.services.invoice_pdf import qr_payload, render_invoice
from app.services.issue_check import check_cancellation
from app.services.monotributo_status import CategoryTable, build_status, load_invoices
from app.services.storage import read_verified
from app.services.windows import exclusion_window, window_totals
from tests.arca_fakes import (
    CAE,
    CUIT,
    fe_authorize_answer,
    fe_consult_answer,
    fe_consult_not_found,
    fex_authorize_answer,
    fex_cmp_answer,
    wsfe_answer,
)
from tests.conftest import minimal_pdf
from tests.test_issuance import (  # noqa: F401  (fixtures)
    ARS,
    CLIENT_CUIT,
    CREDENTIALS,
    NOW,
    PROFILE,
    RATE,
    TODAY,
    USD,
    BrokenStorage,
    _document,
    _pdf_text,
    arca,
    clock,
    factura_c,
    factura_e,
    issuance_api,
    issue,
    issuer,
    storage,
)

E_REQUEST = wsfex.build_request(wsfex.FacturaE(
    7, 4, 2, TODAY, USD, Decimal("1191.384012"), 212, "Acme Inc.", "1 Main St", "12-3456789", 2,
    "Software development", date(2027, 1, 17), "Service period: 01/11/2026 to 30/11/2026",
))
C_REQUEST = wsfe.build_request(wsfe.FacturaC(
    3, 8, TODAY, ARS, 80, int(CLIENT_CUIT), 1, date(2026, 11, 1), date(2026, 11, 30), date(2027, 1, 17),
))
LATER = TODAY + timedelta(days=2)


def cancel(db, fake, storage, invoice, clock, number=1, issue_date=TODAY, **options):
    return credit_note.issue(
        db, fake.transport(), CREDENTIALS, storage, credit_note.CreditNoteRequest(invoice.id, issue_date),
        expected_number=number, clock=clock, **options,
    )


def preview(db, fake, invoice, clock, issue_date=TODAY, **options):
    return credit_note.preview(
        db, fake.transport(), CREDENTIALS, credit_note.CreditNoteRequest(invoice.id, issue_date), clock=clock,
        **options,
    )


def arca_answers_a_credit_note_e(fake, request_id=2, number=1) -> None:
    """ARCA authorizes the credit note of the default Factura E, and shows it when asked."""
    fake.operations |= {
        "FEXAuthorize": fex_authorize_answer(request_id, number),
        "FEXGetCMP": fex_cmp_answer(request_id, number, "4500", "1191.384", voucher_type=21, cancels=(19, 4, 1)),
    }


def arca_answers_a_credit_note_c(fake, number=1) -> None:
    fake.operations |= {
        "FECAESolicitar": fe_authorize_answer(number),
        "FECompConsultar": fe_consult_answer(number, "160000", voucher_type=13, cancels=(11, 3, 1)),
    }


def _xml(service_name: Service, operation: str, **arguments) -> str:
    from lxml import etree

    from app.services.arca.soap import _client

    client = _client(service_name)
    return etree.tostring(client.create_message(client.service, operation, **arguments), encoding="unicode")


# --- The requests, as the manuals want them -------------------------------------------------

def test_credit_note_e_request_follows_the_manual():
    request = wsfex.build_credit_note(wsfex.NotaCreditoE(
        request_id=9, point_of_sale=4, number=1, issue_date=LATER, issuer_cuit=CUIT, invoice=E_REQUEST,
    ))
    assert (request["Id"], request["Cbte_Tipo"], request["Punto_vta"], request["Cbte_nro"]) == (9, 21, 4, 1)
    assert request["Fecha_cbte"] == "20261220" and request["Tipo_expo"] == 2
    # One Factura E, with the issuer's own CUIT (2043, 2047, 2031)
    assert request["Cmps_asoc"] == {"Cmp_asoc": [
        {"Cbte_tipo": 19, "Cbte_punto_vta": 4, "Cbte_nro": 2, "Cbte_cuit": int(CUIT)},
    ]}
    # The invoice's own rate, currency, country, client and amount (2053, 2051, 2050)
    for same in (
        "Moneda_Id", "Moneda_ctz", "Dst_cmp", "Cliente", "Cuit_pais_cliente", "Domicilio_cliente", "Id_impositivo",
        "Imp_total", "Items", "Idioma_cbte", "Obs_comerciales",
    ):
        assert request[same] == E_REQUEST[same], same
    assert request["Moneda_ctz"] == "1191.384012"
    # 1605, 1673, 1620: none of them on a credit note. 1550: empty, but there
    assert not {"CanMisMonExt", "Fecha_pago", "Forma_pago"} & request.keys()
    assert request["Permiso_existente"] == ""


def test_credit_note_e_reaches_the_xml_with_its_invoice_and_without_payment_fields():
    request = wsfex.build_credit_note(wsfex.NotaCreditoE(9, 4, 1, LATER, CUIT, E_REQUEST))
    xml = _xml(Service.WSFEX, "FEXAuthorize", Auth={"Token": "t", "Sign": "s", "Cuit": int(CUIT)}, Cmp=request)
    assert (
        "<ns0:Cmps_asoc><ns0:Cmp_asoc><ns0:Cbte_tipo>19</ns0:Cbte_tipo><ns0:Cbte_punto_vta>4</ns0:Cbte_punto_vta>"
        f"<ns0:Cbte_nro>2</ns0:Cbte_nro><ns0:Cbte_cuit>{CUIT}</ns0:Cbte_cuit></ns0:Cmp_asoc></ns0:Cmps_asoc>"
    ) in xml
    assert "<ns0:Cbte_Tipo>21</ns0:Cbte_Tipo>" in xml and "Permiso_existente" in xml
    for absent in ("CanMisMonExt", "Fecha_pago", "Forma_pago"):
        assert absent not in xml


def test_credit_note_c_request_follows_the_manual():
    request = wsfe.build_credit_note(wsfe.NotaCreditoC(
        point_of_sale=3, number=1, issue_date=LATER, issuer_cuit=CUIT, invoice=C_REQUEST,
    ))
    assert request["FeCabReq"] == {"CantReg": 1, "PtoVta": 3, "CbteTipo": 13}
    (detail,) = request["FeDetReq"]["FECAEDetRequest"]
    assert detail == {
        "Concepto": 2, "DocTipo": 80, "DocNro": 20111111112, "CbteDesde": 1, "CbteHasta": 1, "CbteFch": "20261220",
        "ImpTotal": "160000.00", "ImpTotConc": "0.00", "ImpNeto": "160000.00", "ImpOpEx": "0.00", "ImpTrib": "0.00",
        "ImpIVA": "0.00", "FchServDesde": "20261101", "FchServHasta": "20261130",
        # 10049 wants a due date and 10036 not one before the credit note: its own date, not the invoice's
        "FchVtoPago": "20261220",
        "MonId": "PES", "MonCotiz": "1", "CondicionIVAReceptorId": 1,
        # 10197, 10040: the Factura C it cancels, with its date
        "CbtesAsoc": {"CbteAsoc": [{"Tipo": 11, "PtoVta": 3, "Nro": 8, "Cuit": CUIT, "CbteFch": "20261218"}]},
    }


def test_credit_note_c_reaches_the_xml_with_its_invoice():
    request = wsfe.build_credit_note(wsfe.NotaCreditoC(3, 1, LATER, CUIT, C_REQUEST))
    xml = _xml(Service.WSFE, "FECAESolicitar", Auth={"Token": "t", "Sign": "s", "Cuit": int(CUIT)}, FeCAEReq=request)
    assert (
        "<ns0:CbtesAsoc><ns0:CbteAsoc><ns0:Tipo>11</ns0:Tipo><ns0:PtoVta>3</ns0:PtoVta><ns0:Nro>8</ns0:Nro>"
        f"<ns0:Cuit>{CUIT}</ns0:Cuit><ns0:CbteFch>20261218</ns0:CbteFch></ns0:CbteAsoc></ns0:CbtesAsoc>"
    ) in xml
    assert "<ns0:CbteTipo>13</ns0:CbteTipo>" in xml


def test_every_layer_agrees_on_arcas_voucher_codes():
    assert invoice_pdf.VOUCHER_CODES == {
        ("E", INVOICE): wsfex.FACTURA_E, ("E", CREDIT_NOTE): wsfex.NOTA_CREDITO_E,
        ("C", INVOICE): wsfe.FACTURA_C, ("C", CREDIT_NOTE): wsfe.NOTA_CREDITO_C,
    }
    assert (wsfex.NOTA_CREDITO_E, wsfe.NOTA_CREDITO_C) == (21, 13)


@pytest.mark.parametrize("invoice_type, issue_date, invoice_date, last, message", [
    ("E", TODAY + timedelta(days=1), TODAY, None, "posterior a hoy"),
    ("E", TODAY - timedelta(days=6), TODAY - timedelta(days=30), None, "hasta 5 días"),
    ("C", TODAY - timedelta(days=11), TODAY - timedelta(days=30), None, "hasta 10 días"),
    ("E", TODAY - timedelta(days=2), TODAY - timedelta(days=1), None, "anterior a la de la factura que anula"),
    ("C", TODAY - timedelta(days=3), TODAY - timedelta(days=9), TODAY - timedelta(days=1), "última nota de crédito C"),
])
def test_credit_note_date_follows_arca(invoice_type, issue_date, invoice_date, last, message):
    with pytest.raises(service.IssueRefused, match=message):
        credit_note.check_credit_note_date(invoice_type, issue_date, TODAY, invoice_date, last)


def test_credit_note_date_edges_are_allowed():
    credit_note.check_credit_note_date("E", TODAY - timedelta(days=5), TODAY, TODAY - timedelta(days=5))
    credit_note.check_credit_note_date("C", TODAY - timedelta(days=10), TODAY, TODAY - timedelta(days=10), TODAY - timedelta(days=10))
    credit_note.check_credit_note_date("E", TODAY, TODAY, TODAY)


# --- The protocol ---------------------------------------------------------------------------

def test_a_factura_e_is_cancelled_by_a_credit_note_with_its_own_rate(db_session, arca, storage, issuer, factura_e, clock):
    invoice = issue(db_session, arca, storage, factura_e, clock)
    rates_asked = len(arca.called("FEXGetPARAM_Ctz"))
    arca_answers_a_credit_note_e(arca)

    note = cancel(db_session, arca, storage, invoice, clock)

    assert note.state == "authorized" and note.cae == CAE
    assert (note.document_kind, note.cancels_issuance_id) == (CREDIT_NOTE, invoice.id)
    assert (note.invoice_type, note.point_of_sale, note.number) == ("E", 4, 1)  # its own sequence starts at 1
    assert note.request_id == 2 and note.template_id == invoice.template_id  # the Id is shared, never reused
    assert len(arca.called("FEXAuthorize")) == 2  # the invoice, and the credit note once
    body = arca.called("FEXAuthorize")[-1].body
    assert "<ns0:Cbte_Tipo>21</ns0:Cbte_Tipo>" in body and "<ns0:Moneda_ctz>1191.3840</ns0:Moneda_ctz>" in body
    assert "<ns0:Cbte_nro>1</ns0:Cbte_nro><ns0:Cbte_cuit>" in body  # the invoice it names
    assert "CanMisMonExt" not in body and "Fecha_pago" not in body and "Forma_pago" not in body
    # The rate is the invoice's: ARCA isn't asked for one. The number is the credit notes' own.
    assert len(arca.called("FEXGetPARAM_Ctz")) == rates_asked
    assert "<ns0:Cbte_Tipo>21</ns0:Cbte_Tipo>" in arca.called("FEXGetLast_CMP")[-1].body

    row = db_session.get(Invoice, note.invoice_id)
    sale = db_session.get(Invoice, invoice.invoice_id)
    assert (row.document_kind, row.cancels_invoice_id) == (CREDIT_NOTE, sale.id)
    assert row.status == "ISSUED" and row.locked_at is not None and row.arca_environment == "homologacion"
    assert (row.invoice_type, row.invoice_number, row.issue_date) == ("E", "00004-00000001", "2026-12-18")
    assert (row.currency, row.total_original, row.fx_rate, row.total_ars) == (
        sale.currency, sale.total_original, sale.fx_rate, sale.total_ars,
    )
    assert (row.fx_date, row.fx_source) == (sale.fx_date, "ARCA")  # the same rate is from the same day
    db_session.refresh(sale)
    assert sale.cancelled_by.id == row.id and sale.locked_at is not None  # the invoice itself is untouched

    # Read back under its own type, and compared with the invoice it names
    assert "<ns0:Cbte_tipo>21</ns0:Cbte_tipo>" in arca.called("FEXGetCMP")[-1].body
    assert service.verification_of(note)["outcome"] == "verified"


def test_a_factura_c_is_cancelled_by_a_credit_note(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    arca_answers_a_credit_note_c(arca)

    note = cancel(db_session, arca, storage, invoice, clock)

    assert note.state == "authorized" and (note.document_kind, note.number, note.request_id) == (CREDIT_NOTE, 1, None)
    body = arca.called("FECAESolicitar")[-1].body
    assert "<ns0:CbteTipo>13</ns0:CbteTipo>" in body and "<ns0:FchVtoPago>20261218</ns0:FchVtoPago>" in body
    assert "<ns0:Tipo>11</ns0:Tipo><ns0:PtoVta>3</ns0:PtoVta><ns0:Nro>1</ns0:Nro>" in body
    assert "<ns0:CbteTipo>13</ns0:CbteTipo>" in arca.called("FECompUltimoAutorizado")[-1].body
    row = db_session.get(Invoice, note.invoice_id)
    assert (row.document_kind, row.cancels_invoice_id) == (CREDIT_NOTE, invoice.invoice_id)
    assert (row.invoice_number, row.total_ars, row.fx_date) == ("00003-00000001", ARS, "2026-12-18")
    assert "<ns0:CbteTipo>13</ns0:CbteTipo>" in arca.called("FECompConsultar")[-1].body
    assert service.verification_of(note)["outcome"] == "verified"


def test_the_read_back_notices_a_credit_note_that_names_another_invoice(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    arca_answers_a_credit_note_c(arca)
    arca.operations["FECompConsultar"] = fe_consult_answer(1, "160000", voucher_type=13, cancels=(11, 3, 7))
    check = service.verification_of(cancel(db_session, arca, storage, invoice, clock))
    assert check["outcome"] == "mismatch"
    assert check["differences"] == [{"field": "cancels", "sent": "11-3-1", "found": "11-3-7"}]


def test_cancelling_takes_the_invoice_out_of_the_totals(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    shown = preview(db_session, arca, invoice, clock)
    assert (shown.check.total_before, shown.check.total_after) == (ARS, Decimal(0))
    assert (shown.number, shown.payment_due, shown.rate_date) == (1, TODAY, None)
    assert shown.blocked_by is None and not shown.invoice_mismatch and shown.missing_issuer_fields == []

    arca_answers_a_credit_note_c(arca)
    cancel(db_session, arca, storage, invoice, clock)
    totals = window_totals(exclusion_window(TODAY), load_invoices(db_session))
    assert totals.locked_total == Decimal(0) and len(totals.cancelled) == 1


def _sale(invoice_id: str, issue_date: str, total: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=invoice_id, issue_date=issue_date, total_ars=Decimal(total), invoice_number=invoice_id,
        locked_at=NOW.replace(tzinfo=None), document_kind=INVOICE, cancels_invoice_id=None,
    )


def test_the_cancellation_check_only_lowers_the_windows_that_hold_both():
    sales = [_sale("old", "2025-10-10", "300000"), _sale("new", "2026-12-01", "200000")]
    now = NOW.replace(tzinfo=None)
    inside = check_cancellation(TODAY, PROFILE, sales, [], "new", TODAY, Decimal("200000"), now)
    assert (inside.total_before, inside.total_after) == (Decimal("200000"), Decimal(0))
    # An invoice that already left the rolling window: its credit note subtracts nothing from it
    outside = check_cancellation(TODAY, PROFILE, sales, [], "old", TODAY, Decimal("300000"), now)
    assert (outside.total_before, outside.total_after) == (Decimal("200000"), Decimal("200000"))
    assert not inside.exceeds_k and not inside.judged  # no category table here: nothing to judge against


def test_cancelling_does_not_erase_having_passed_k_on_an_earlier_day():
    """The credit note comes days after the invoice: the dashboard keeps showing the breach, and so does the check."""
    now = NOW.replace(tzinfo=None)
    table = CategoryTable("t", date(2026, 1, 1), {letter: Decimal(1000 * n) for n, letter in enumerate("ABCDEFGHIJK", 1)})
    sales = [_sale("base", "2026-11-01", "9000"), _sale("over", "2026-12-01", "3000")]
    later = check_cancellation(TODAY, PROFILE, sales, [table], "over", TODAY, Decimal("3000"), now)
    assert later.total_after == Decimal("9000") and later.left_to_k == Decimal("2000")
    assert later.exceeds_k and later.level_after == "danger"

    credit = SimpleNamespace(**(vars(_sale("nc", TODAY.isoformat(), "3000")) | {
        "document_kind": CREDIT_NOTE, "cancels_invoice_id": "over",
    }))
    assert build_status(TODAY, PROFILE, [*sales, credit], [table]).exclusion.status == "danger"

    same_day = check_cancellation(TODAY, PROFILE, sales, [table], "over", date(2026, 12, 1), Decimal("3000"), now)
    assert not same_day.exceeds_k and same_day.level_after != "danger"


def test_a_preview_reads_and_sends_nothing(db_session, arca, storage, issuer, factura_e, clock):
    invoice = issue(db_session, arca, storage, factura_e, clock)
    shown = preview(db_session, arca, invoice, clock, issue_date=TODAY)
    assert shown.number == 1 and shown.rate_date == date(2026, 12, 17) and shown.payment_due is None
    assert shown.invoice.client_name == "Acme Inc." and shown.invoice.total == USD
    assert len(arca.called("FEXAuthorize")) == 1  # only the invoice's
    assert db_session.scalars(select(ArcaIssuance).where(ArcaIssuance.document_kind == CREDIT_NOTE)).all() == []


def test_the_preview_warns_when_the_invoice_differs_from_arca(db_session, arca, storage, issuer, factura_e, clock):
    arca.operations["FEXGetCMP"] = fex_cmp_answer(1, 1, "4400", "1191.384")  # ARCA shows another total
    invoice = issue(db_session, arca, storage, factura_e, clock)
    assert service.verification_of(invoice)["outcome"] == "mismatch"
    assert preview(db_session, arca, invoice, clock).invoice_mismatch  # a warning: cancelling is still possible


# --- What can't be cancelled ----------------------------------------------------------------

def test_only_an_authorized_invoice_of_tevildo_is_cancelled(db_session, arca, storage, issuer, factura_c, clock):
    with pytest.raises(service.NotFound):
        preview(db_session, arca, type("Missing", (), {"id": "nope"}), clock)

    arca.operations["FECAESolicitar"] = fe_authorize_answer(1, result="R", observations=((10015, "DocNro inválido"),))
    rejected = issue(db_session, arca, storage, factura_c, clock)
    with pytest.raises(service.IssueRefused, match="que ARCA autorizó"):
        cancel(db_session, arca, storage, rejected, clock)

    arca.operations["FECAESolicitar"] = fe_authorize_answer(1)
    missing_pdf = issue(db_session, arca, BrokenStorage(storage.root / "broken"), factura_c, clock)
    assert missing_pdf.state == "authorized" and missing_pdf.invoice_id is None
    with pytest.raises(service.IssueRefused, match="le falta el PDF"):
        cancel(db_session, arca, storage, missing_pdf, clock)
    assert len(arca.called("FECAESolicitar")) == 2  # the two invoices: no credit note was ever sent


def test_an_invoice_is_cancelled_only_once(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    arca_answers_a_credit_note_c(arca)
    note = cancel(db_session, arca, storage, invoice, clock)
    sent = len(arca.called("FECAESolicitar"))

    with pytest.raises(service.IssueRefused, match="ya tiene una nota de crédito .00003-00000001"):
        cancel(db_session, arca, storage, invoice, clock, number=2)
    with pytest.raises(service.IssueRefused, match="no se anula con otra nota de crédito"):
        cancel(db_session, arca, storage, note, clock, number=2)
    assert len(arca.called("FECAESolicitar")) == sent
    assert not credit_note.can_cancel(db_session, invoice) and not credit_note.can_cancel(db_session, note)


def test_an_invoice_of_another_cuit_is_not_cancelled(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    asked = len(arca.sent)
    other = replace(CREDENTIALS, cuit="20111111112")
    request = credit_note.CreditNoteRequest(invoice.id, TODAY)
    with pytest.raises(service.IssueRefused, match="otro CUIT"):
        credit_note.preview(db_session, arca.transport(), other, request, clock=clock)
    with pytest.raises(service.IssueRefused, match="otro CUIT"):
        credit_note.issue(db_session, arca.transport(), other, storage, request, expected_number=1, clock=clock)
    assert len(arca.sent) == asked


def _uploaded_credit_note(db, cancels_invoice_id: str | None = None) -> Invoice:
    stored = StoredFile(
        id=str(uuid.uuid4()), relative_path=f"invoices/2026/12/{uuid.uuid4()}.pdf", sha256="0" * 64,
        mime_type="application/pdf", byte_size=len(minimal_pdf()),
    )
    row = Invoice(
        id=str(uuid.uuid4()), status="PARSED", document_kind=CREDIT_NOTE, cancels_invoice_id=cancels_invoice_id,
        invoice_number="00002-00000009", stored_file_id=stored.id,
    )
    db.add(stored)
    db.flush()
    db.add(row)
    db.commit()
    return row


def test_an_invoice_with_an_uploaded_credit_note_is_not_cancelled_again(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    _uploaded_credit_note(db_session, invoice.invoice_id)  # linked, not even locked yet
    with pytest.raises(service.IssueRefused, match="ya tiene una nota de crédito .00002-00000009"):
        preview(db_session, arca, invoice, clock)


def test_one_live_credit_note_per_invoice_is_enforced_by_the_database(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)

    def attempt(number: int, point_of_sale: int, state: str) -> None:
        db_session.add(ArcaIssuance(
            id=str(uuid.uuid4()), environment="homologacion", invoice_type="C", point_of_sale=point_of_sale,
            number=number, document_kind=CREDIT_NOTE, cancels_issuance_id=invoice.id, request_json="{}",
            state=state, created_at=NOW.replace(tzinfo=None),
        ))
        db_session.commit()

    attempt(1, 3, "rejected")  # a refused attempt doesn't hold the invoice
    attempt(1, 3, "authorized")
    with pytest.raises(IntegrityError):  # even on another punto de venta
        attempt(1, 5, "pending")
    db_session.rollback()

    # A credit note without its invoice, or an invoice with one, can't be written at all
    for kind, cancels in ((CREDIT_NOTE, None), (INVOICE, invoice.id)):
        db_session.add(ArcaIssuance(
            id=str(uuid.uuid4()), environment="homologacion", invoice_type="C", point_of_sale=9, number=1,
            document_kind=kind, cancels_issuance_id=cancels, request_json="{}", state="rejected",
            created_at=NOW.replace(tzinfo=None),
        ))
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()


def test_a_rejected_credit_note_leaves_the_invoice_as_it_was(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    arca.operations["FECAESolicitar"] = fe_authorize_answer(1, result="R", observations=((10016, "Fecha"),))
    rejected = cancel(db_session, arca, storage, invoice, clock)
    assert rejected.state == "rejected" and rejected.invoice_id is None and rejected.error_code == "10016"
    assert db_session.get(Invoice, invoice.invoice_id).cancelled_by is None
    assert credit_note.can_cancel(db_session, invoice)  # nothing is resent by itself: a person may start again

    arca_answers_a_credit_note_c(arca)
    assert cancel(db_session, arca, storage, invoice, clock).state == "authorized"  # the number was free


def test_the_date_must_fit_the_invoice_and_arcas_window(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    with pytest.raises(service.IssueRefused, match="anterior a la de la factura que anula"):
        cancel(db_session, arca, storage, invoice, clock, issue_date=TODAY - timedelta(days=1))
    with pytest.raises(service.IssueRefused, match="posterior a hoy"):
        cancel(db_session, arca, storage, invoice, clock, issue_date=TODAY + timedelta(days=1))
    clock.advance(days=11)
    with pytest.raises(service.IssueRefused, match="hasta 10 días"):
        cancel(db_session, arca, storage, invoice, clock, issue_date=TODAY)
    assert len(arca.called("FECAESolicitar")) == 1  # the invoice's


def test_the_previewed_number_must_still_be_arcas(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    with pytest.raises(service.PreviewOutdated, match="sino el 1"):
        cancel(db_session, arca, storage, invoice, clock, number=4)
    assert len(arca.called("FECAESolicitar")) == 1
    assert db_session.scalars(select(ArcaIssuance).where(ArcaIssuance.document_kind == CREDIT_NOTE)).all() == []


# --- Sequences: invoices and credit notes are numbered apart ---------------------------------

def test_an_unknown_credit_note_blocks_credit_notes_but_not_invoices(db_session, arca, storage, issuer, factura_c, clock):
    first = issue(db_session, arca, storage, factura_c, clock)
    arca.operations["FECompUltimoAutorizado"] = lambda: wsfe_answer(
        0 if "<ns0:CbteTipo>13</ns0:CbteTipo>" in arca.sent[-1].body else 1
    )
    arca.operations["FECAESolicitar"] = fe_authorize_answer(2)
    second = issue(db_session, arca, storage, factura_c, clock, number=2)

    arca.operations["FECAESolicitar"] = requests.ConnectionError()
    unknown = cancel(db_session, arca, storage, first, clock)
    assert unknown.state == "unknown" and unknown.invoice_id is None
    assert db_session.get(Invoice, first.invoice_id).cancelled_by is None  # not cancelled until ARCA says so

    # No other credit note on that punto de venta until it is resolved...
    assert preview(db_session, arca, second, clock).blocked_by.id == unknown.id
    with pytest.raises(service.SequenceBlocked, match="Primero resolvé la nota de crédito C 00003-00000001"):
        cancel(db_session, arca, storage, second, clock)
    assert not credit_note.can_cancel(db_session, first)
    # ...but invoices are another sequence
    arca.operations["FECompUltimoAutorizado"] = lambda: wsfe_answer(
        0 if "<ns0:CbteTipo>13</ns0:CbteTipo>" in arca.sent[-1].body else 2
    )
    arca.operations["FECAESolicitar"] = fe_authorize_answer(3)
    assert issue(db_session, arca, storage, factura_c, clock, number=3).state == "authorized"


def test_an_unknown_invoice_does_not_block_a_credit_note(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    arca.operations["FECompUltimoAutorizado"] = lambda: wsfe_answer(
        0 if "<ns0:CbteTipo>13</ns0:CbteTipo>" in arca.sent[-1].body else 1
    )
    arca.operations["FECAESolicitar"] = requests.ConnectionError()
    assert issue(db_session, arca, storage, factura_c, clock, number=2).state == "unknown"

    arca_answers_a_credit_note_c(arca)
    assert cancel(db_session, arca, storage, invoice, clock).state == "authorized"


def test_an_unknown_credit_note_is_resolved_by_asking_arca_for_its_own_number(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    arca.operations["FECAESolicitar"] = requests.ReadTimeout()
    unknown = cancel(db_session, arca, storage, invoice, clock)
    sent = len(arca.called("FECAESolicitar"))
    clock.advance(minutes=3)

    # ARCA has it: authorized, and only now the invoice is cancelled
    arca.operations |= {
        "FECompConsultar": fe_consult_answer(1, "160000", voucher_type=13, cancels=(11, 3, 1)),
        "FECompUltimoAutorizado": wsfe_answer(1),
    }
    resolved = service.resolve(db_session, arca.transport(), CREDENTIALS, storage, unknown.id, clock=clock)
    assert resolved.state == "authorized" and resolved.cae == CAE
    assert "<ns0:CbteTipo>13</ns0:CbteTipo>" in arca.called("FECompConsultar")[-1].body
    assert "<ns0:CbteTipo>13</ns0:CbteTipo>" in arca.called("FECompUltimoAutorizado")[-1].body
    row = db_session.get(Invoice, resolved.invoice_id)
    assert (row.document_kind, row.cancels_invoice_id) == (CREDIT_NOTE, invoice.invoice_id)
    assert len(arca.called("FECAESolicitar")) == sent  # resolving never sends


def test_a_credit_note_arca_does_not_have_frees_the_invoice(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    arca.operations["FECAESolicitar"] = requests.ReadTimeout()
    unknown = cancel(db_session, arca, storage, invoice, clock)
    clock.advance(minutes=3)
    arca.operations |= {"FECompConsultar": fe_consult_not_found(), "FECompUltimoAutorizado": wsfe_answer(0)}
    resolved = service.resolve(db_session, arca.transport(), CREDENTIALS, storage, unknown.id, clock=clock)
    assert resolved.state == "not_issued" and "esta nota de crédito" in resolved.error_message
    assert credit_note.can_cancel(db_session, invoice)


@pytest.mark.parametrize("cancels", [(11, 3, 7), None])
def test_a_credit_note_for_another_invoice_is_never_taken_for_this_one(
    db_session, arca, storage, issuer, factura_c, clock, cancels,
):
    """Same client, amount and day, but it cancels another invoice (e.g. issued from another database)."""
    invoice = issue(db_session, arca, storage, factura_c, clock)
    arca.operations["FECAESolicitar"] = requests.ReadTimeout()
    unknown = cancel(db_session, arca, storage, invoice, clock)
    clock.advance(minutes=3)
    arca.operations |= {
        "FECompConsultar": fe_consult_answer(1, "160000", voucher_type=13, cancels=cancels),
        "FECompUltimoAutorizado": wsfe_answer(1),
    }
    resolved = service.resolve(db_session, arca.transport(), CREDENTIALS, storage, unknown.id, clock=clock)
    assert resolved.state == "conflict" and resolved.cae is None and resolved.invoice_id is None
    assert db_session.get(Invoice, invoice.invoice_id).cancelled_by is None
    conflict = service.conflict_of(resolved)
    assert (conflict.sent["cancels"], conflict.found["cancels"]) == ("11-3-1", "11-3-7" if cancels else "")


# --- After the CAE ----------------------------------------------------------------------------

def test_a_failed_pdf_keeps_the_credit_note_and_can_be_completed(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    arca_answers_a_credit_note_c(arca)
    note = cancel(db_session, arca, BrokenStorage(storage.root / "broken"), invoice, clock)
    assert note.state == "authorized" and note.invoice_id is None
    # ARCA has the credit note: no second one, although the invoice doesn't show as cancelled yet
    with pytest.raises(service.IssueRefused, match="ya autorizó una nota de crédito"):
        cancel(db_session, arca, storage, invoice, clock, number=2)

    completed = service.complete(db_session, storage, note.id, clock=clock)
    assert db_session.get(Invoice, completed.invoice_id).cancels_invoice_id == invoice.invoice_id
    assert service.complete(db_session, storage, note.id, clock=clock).invoice_id == completed.invoice_id


def test_completing_refuses_when_another_credit_note_took_the_invoice(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    arca_answers_a_credit_note_c(arca)
    note = cancel(db_session, arca, BrokenStorage(storage.root / "broken"), invoice, clock)
    _uploaded_credit_note(db_session, invoice.invoice_id)
    with pytest.raises(service.NotResolvable, match="ya tiene otra nota de crédito"):
        service.complete(db_session, storage, note.id, clock=clock)
    db_session.refresh(note)
    assert note.state == "authorized" and note.invoice_id is None  # the CAE is kept


def test_completing_twice_at_once_ends_the_same_for_both(db_session, arca, storage, issuer, factura_c, clock, monkeypatch):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    arca_answers_a_credit_note_c(arca)
    note = cancel(db_session, arca, BrokenStorage(storage.root / "broken"), invoice, clock)

    # The other request saves it after this one saw it unfinished
    original, others = service._cancelled_invoice_id, []

    def overtaken(db, issuance):
        if not others:
            others.append(None)
            with Session(db.get_bind()) as other:
                others.append(service.complete(other, storage, issuance.id, clock=clock).invoice_id)
        return original(db, issuance)

    monkeypatch.setattr(service, "_cancelled_invoice_id", overtaken)
    completed = service.complete(db_session, storage, note.id, clock=clock)
    assert completed.invoice_id == others[1] is not None
    assert len(db_session.scalars(select(Invoice).where(Invoice.document_kind == CREDIT_NOTE)).all()) == 1


# --- Production is refused --------------------------------------------------------------------

def test_production_is_refused_before_anything_happens(db_session, arca, storage, issuer, factura_c, clock):
    invoice = issue(db_session, arca, storage, factura_c, clock)
    asked, rows = len(arca.sent), len(db_session.scalars(select(ArcaIssuance)).all())
    with pytest.raises(ProductionRefused):
        preview(db_session, arca, invoice, clock, environment=Environment.PRODUCCION)
    with pytest.raises(ProductionRefused):
        cancel(db_session, arca, storage, invoice, clock, environment=Environment.PRODUCCION)
    assert len(arca.sent) == asked and len(db_session.scalars(select(ArcaIssuance)).all()) == rows


def test_the_shared_sender_refuses_production_by_itself(db_session, arca, storage, issuer, factura_c, clock):
    """record_and_send() is the last step before ARCA: it must not rely on its callers' checks."""
    session = service.ArcaSession(db_session, arca.transport(), CREDENTIALS, Environment.HOMOLOGACION, "C")
    session.environment = Environment.PRODUCCION
    row = ArcaIssuance(
        id=str(uuid.uuid4()), environment="produccion", invoice_type="C", point_of_sale=3, number=1,
        request_json="{}", state="pending", created_at=NOW.replace(tzinfo=None),
    )
    with pytest.raises(ProductionRefused):
        service.record_and_send(db_session, session, storage, row, {}, clock)
    assert arca.called("FECAESolicitar") == [] and db_session.scalars(select(ArcaIssuance)).all() == []


# --- The PDF and the QR -----------------------------------------------------------------------

def _credit_note_document(**changes):
    return _document(**({
        "document_kind": CREDIT_NOTE, "number": 1, "cancels_number": "00003-00000008", "cancels_date": TODAY,
        "issue_date": LATER, "payment_due": LATER,
    } | changes))


def test_the_credit_note_pdf_names_the_invoice_it_cancels():
    text, _ = _pdf_text(render_invoice(_credit_note_document()))
    for expected in (
        "COMPROBANTE DE PRUEBA – SIN VALIDEZ FISCAL", "NOTA DE CRÉDITO", "COD. 013", "00003 00000001",
        "Comprobante que anula", "Factura C 00003-00000008 del 18/12/2026", "Enyare SA", "$ 160.000,00", CAE,
    ):
        assert expected in text, expected
    assert "FACTURA" not in text.replace("Factura C 00003-00000008", "")
    assert json.loads(qr_payload(_credit_note_document()))["tipoCmp"] == 13


def test_the_credit_note_e_pdf_drops_what_arca_was_not_told():
    document = _credit_note_document(
        invoice_type="E", point_of_sale=4, currency="USD", total=USD, rate=Decimal(RATE),
        total_ars=Decimal("5361228.00"), language=2, client_id_label="Tax ID", client_id="12-3456789",
        client_iva_condition=None, client_country="ESTADOS UNIDOS", payment_method=None, payment_due=None,
        cancels_number="00004-00000001", qr_doc_type=None, qr_doc_number=None,
        notes="Service period: 01/11/2026 to 30/11/2026",
    )
    text, _ = _pdf_text(render_invoice(document))
    for expected in (
        "CREDIT NOTE", "COD. 021", "Cancels", "Invoice E 00004-00000001 dated 18/12/2026", "1.191,384000",
        "Credit note No.", "Authorized credit note",
    ):
        assert expected in text, expected
    for absent in ("Payment method", "Payment due", "Paid in the same foreign currency", "Invoice No.", "Authorized invoice"):
        assert absent not in text, absent
    payload = json.loads(qr_payload(document))
    assert (payload["tipoCmp"], payload["nroCmp"], payload["ctz"]) == (21, 1, 1191.384)


def _pages(pdf: bytes) -> list[str]:
    with pdfplumber.open(BytesIO(pdf)) as document:
        return [page.extract_text() for page in document.pages]


@pytest.mark.parametrize("length", [700, 1000])
def test_a_long_description_never_reaches_the_cae(length):
    """Everything as long as the forms allow: the totals and ARCA's authorization go on a second page."""
    document = _credit_note_document(
        description=("desarrollo de software " * 50)[:length], issuer_address="Avenida Siempreviva 742 " * 12,
        client_name="Cliente " * 25, client_address="Calle Falsa 123, " * 17,
    )
    pages = _pages(render_invoice(document))
    assert len(pages) == 2
    assert CAE not in pages[0] and CAE in pages[1]
    assert "$ 160.000,00" not in pages[0] and "$ 160.000,00" in pages[1]  # the total, next to the CAE
    assert all("00003 00000001" in page and "SIN VALIDEZ FISCAL" in page for page in pages)
    with pdfplumber.open(BytesIO(render_invoice(document))) as opened:
        first = opened.pages[0]
        assert max(char["bottom"] for char in first.chars) < first.height - 20  # nothing falls off the page
    assert render_invoice(document) == render_invoice(document)
    assert len(_pages(render_invoice(_credit_note_document()))) == 1


def test_the_credit_note_pdf_is_stored_and_rebuilt_identically(db_session, arca, storage, issuer, factura_e, clock):
    invoice = issue(db_session, arca, storage, factura_e, clock)
    arca_answers_a_credit_note_e(arca)
    note = cancel(db_session, arca, storage, invoice, clock)
    stored = db_session.get(StoredFile, db_session.get(Invoice, note.invoice_id).stored_file_id)
    assert stored.relative_path == f"invoices/2026/12/{note.id}.pdf"
    pdf = read_verified(storage, stored)
    assert render_invoice(service.printed_document(note)) == pdf
    text, _ = _pdf_text(pdf)
    assert "CREDIT NOTE" in text and "Invoice E 00004-00000001 dated 18/12/2026" in text
    assert "Service period: 01/11/2026 to 30/11/2026" in text  # the invoice's own notes, as sent to ARCA


def test_an_invoice_stored_before_credit_notes_existed_still_prints_the_same(db_session, arca, storage, issuer, factura_e, clock):
    invoice = issue(db_session, arca, storage, factura_e, clock)
    pdf = render_invoice(service.printed_document(invoice))
    stored = json.loads(invoice.request_json)
    for new_field in ("document_kind", "cancels_number", "cancels_date"):
        del stored["printed"][new_field]
    invoice.request_json = json.dumps(stored)
    assert render_invoice(service.printed_document(invoice)) == pdf


# --- The API ----------------------------------------------------------------------------------

@pytest.fixture
def api(issuance_api, monkeypatch):
    monkeypatch.setattr(credit_note, "argentina_today", lambda now=None: TODAY)
    return issuance_api


def _issue_by_api(api, template, amount: str, **confirm) -> dict:
    body = {"template_id": template.id, "issue_date": "2026-12-18", "amount": amount, "expected_number": 1}
    issued = api.post("/api/issuance", json=body | confirm)
    assert issued.status_code == 200, issued.text
    return issued.json()


def test_api_preview_and_issue_a_credit_note(api, arca, issuer, factura_e):
    invoice = _issue_by_api(api, factura_e, "4500.00", expected_rate=RATE)
    assert invoice["document_kind"] == "invoice" and invoice["cancellable"] and invoice["credit_note"] is None

    body = {"issuance_id": invoice["id"], "issue_date": "2026-12-18"}
    shown = api.post("/api/issuance/credit-note/preview", json=body)
    assert shown.status_code == 200, shown.text
    shown = shown.json()
    assert (shown["invoice_type"], shown["number_text"], shown["issue_date"]) == ("E", "00004-00000001", "2026-12-18")
    assert (shown["total"], shown["rate"], shown["rate_date"], shown["total_ars"]) == (
        "4500.00", RATE, "2026-12-17", "5361228.00",
    )
    assert shown["cancels"] == {
        "issuance_id": invoice["id"], "invoice_id": invoice["invoice_id"], "number_text": "00004-00000001",
        "issue_date": "2026-12-18",
    }
    assert shown["payment_due"] is None and shown["client_name"] == "Acme Inc." and shown["is_test"]
    assert (shown["check"]["total_before"], shown["check"]["total_after"]) == ("5361228.00", "0.00")
    assert shown["blocked_by"] is None and not shown["invoice_mismatch"] and shown["missing_issuer_fields"] == []
    assert len(arca.called("FEXAuthorize")) == 1  # previewing sent nothing

    arca_answers_a_credit_note_e(arca)
    note = api.post("/api/issuance/credit-note", json=body | {"expected_number": 1})
    assert note.status_code == 200, note.text
    note = note.json()
    assert note["state"] == "authorized" and note["document_kind"] == "credit_note" and not note["cancellable"]
    assert note["cancels"]["issuance_id"] == invoice["id"] and note["verification"]["outcome"] == "verified"

    again = api.get(f"/api/issuance/{invoice['id']}").json()
    assert not again["cancellable"]
    assert again["credit_note"] == {
        "issuance_id": note["id"], "number_text": "00004-00000001", "state": "authorized",
        "invoice_id": note["invoice_id"],
    }
    sale = api.get(f"/api/invoices/{invoice['invoice_id']}").json()
    assert sale["cancelled_by"]["id"] == note["invoice_id"] and sale["cancelled_by"]["locked_at"]
    row = api.get(f"/api/invoices/{note['invoice_id']}").json()
    assert row["document_kind"] == "credit_note" and row["cancels"]["id"] == invoice["invoice_id"]
    assert row["issuance"]["id"] == note["id"] and row["missing_lock_fields"] == []
    assert api.get(f"/api/invoices/{note['invoice_id']}/pdf").content.startswith(b"%PDF")
    assert {row["document_kind"] for row in api.get("/api/issuance").json()} == {"invoice", "credit_note"}


def test_api_says_why_nothing_was_sent(api, arca, issuer, factura_c):
    invoice = _issue_by_api(api, factura_c, "160000.00")
    body = {"issuance_id": invoice["id"], "issue_date": "2026-12-18"}
    outdated = api.post("/api/issuance/credit-note", json=body | {"expected_number": 5})
    assert outdated.status_code == 409 and "Revisá la vista previa" in outdated.json()["detail"]
    early = api.post("/api/issuance/credit-note/preview", json=body | {"issue_date": "2026-12-17"})
    assert early.status_code == 422 and "anterior a la de la factura" in early.json()["detail"]
    assert api.post("/api/issuance/credit-note/preview", json=body | {"issuance_id": "nope"}).status_code == 404
    assert api.post("/api/issuance/credit-note", json=body).status_code == 422  # no expected_number
    assert len(arca.called("FECAESolicitar")) == 1


def test_api_says_nothing_was_issued_only_when_that_is_certain(api, arca, issuer, factura_c):
    invoice = _issue_by_api(api, factura_c, "160000.00")
    body = {"issuance_id": invoice["id"], "issue_date": "2026-12-18"}
    confirm = body | {"expected_number": 1}
    answering = arca.operations["FECompUltimoAutorizado"]

    arca.operations["FECompUltimoAutorizado"] = requests.ReadTimeout()
    template = {"template_id": factura_c.id, "issue_date": "2026-12-18", "amount": "1000.00"}
    for path, asked in [
        ("/credit-note/preview", body), ("/credit-note", confirm),
        ("/preview", template), ("", template | {"expected_number": 2}),
    ]:
        failed = api.post(f"/api/issuance{path}", json=asked)
        assert failed.status_code == 502
        assert failed.json()["detail"] == (
            "ARCA no respondió a tiempo. No se emitió nada: probá de nuevo más tarde."
        )
    assert len(arca.called("FECAESolicitar")) == 1  # only the invoice

    # Once it was sent, a failed question about it says nothing of the kind
    arca.operations["FECompUltimoAutorizado"] = answering
    arca.operations["FECAESolicitar"] = requests.ReadTimeout()
    unknown = api.post("/api/issuance/credit-note", json=confirm).json()
    assert unknown["state"] == "unknown"
    assert "No se emitió nada" not in (unknown["error_message"] or "")


def test_api_keeps_an_uploaded_credit_note_off_an_invoice_tevildo_is_cancelling(api, arca, db_session, issuer, factura_c):
    invoice = _issue_by_api(api, factura_c, "160000.00")
    arca.operations["FECAESolicitar"] = requests.ConnectionError()
    body = {"issuance_id": invoice["id"], "issue_date": "2026-12-18", "expected_number": 1}
    unknown = api.post("/api/issuance/credit-note", json=body).json()
    assert unknown["state"] == "unknown" and unknown["unresolved"]
    assert api.get(f"/api/issuance/{invoice['id']}").json()["credit_note"]["state"] == "unknown"

    uploaded = _uploaded_credit_note(db_session)
    linked = api.put(f"/api/invoices/{uploaded.id}", json={"cancels_invoice_id": invoice["invoice_id"]})
    assert linked.status_code == 422 and "emitida desde Tevildo" in linked.json()["detail"]
