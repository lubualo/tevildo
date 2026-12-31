"""
Credit notes (notas de crédito), step 8.5: the rules that tie one to its
invoice (services/invoice_rules.py), the invoice API around them, what the
parser reads from one, and how the pair shows in the Monotributo figures and
the accountant exports. How the pair counts in a window is unit-tested in
test_windows.py.

API tests run on Postgres; the dates are relative to today because the usage
endpoint and the exports use today's windows.
"""
import io
import json
import uuid
import zipfile
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook
from sqlalchemy.exc import IntegrityError

from app.models import Invoice, StoredFile
from app.models.invoice import CREDIT_NOTE, INVOICE
from app.services.invoice_rules import credit_note_lock_problem, link_problem, missing_lock_fields
from app.services.pdf_parser import InvoiceParser
from app.services.windows import argentina_today
from tests.conftest import minimal_pdf

SALE_NUMBER = "00002-00000003"
NOTE_NUMBER = "00002-00000001"  # credit notes have their own numbering: it may repeat an invoice's
USD_SALE = {
    "invoice_type": "E", "client_name": "Acme Inc.", "currency": "USD",
    "total_original": 2378.54, "fx_rate": 1391.0, "total_ars": 3308549.14,
}


def _day(days_ago: int) -> str:
    return (argentina_today() - timedelta(days=days_ago)).isoformat()


# --- Rules (pure) -----------------------------------------------------------

def _document(**overrides) -> SimpleNamespace:
    fields = {
        "document_kind": INVOICE, "cancels_invoice_id": None, "invoice_type": "E",
        "invoice_number": SALE_NUMBER, "issue_date": "2026-05-04", "currency": "USD",
        "total_original": Decimal("2378.54"), "fx_rate": Decimal("1391.000000"),
        "total_ars": Decimal("3308549.14"), "locked_at": "2026-05-05T00:00:00",
    }
    return SimpleNamespace(**(fields | overrides))


def _note(**overrides) -> SimpleNamespace:
    return _document(**({"document_kind": CREDIT_NOTE, "cancels_invoice_id": "sale", "invoice_number": NOTE_NUMBER}
                        | overrides))


def test_a_credit_note_needs_the_invoice_it_cancels():
    assert missing_lock_fields(_note(cancels_invoice_id=None)) == ["cancels_invoice_id"]
    assert missing_lock_fields(_note()) == []
    assert missing_lock_fields(_document()) == []  # an invoice never needs one


def test_a_full_credit_note_for_a_locked_invoice_can_be_locked():
    assert credit_note_lock_problem(_note(), _document()) is None


def test_a_credit_note_may_carry_another_exchange_rate():
    # ARCA's website dates the rate by the credit note: the pesos differ, the dollars don't
    note = _note(fx_rate=Decimal("1420.000000"), total_ars=Decimal("3377526.80"), issue_date="2026-05-20")
    assert credit_note_lock_problem(note, _document()) is None


@pytest.mark.parametrize("note, sale, words", [
    (_note(), _document(locked_at=None), "Bloqueá primero la factura 00002-00000003"),
    (_note(invoice_type="C"), _document(), "tienen que ser del mismo tipo"),
    (_note(currency="ARS"), _document(), "tienen que estar en la misma moneda"),
    (_note(total_original=Decimal("1000.00")), _document(), "solo registra anulaciones totales"),
    (_note(issue_date="2026-05-03"), _document(), "no puede tener fecha anterior"),
    # An invoice locked before the lock rule existed may lack what the credit note is compared with
    (_note(), _document(issue_date=None), "está bloqueada sin fecha de emisión"),
    (_note(), _document(invoice_type=None, total_original=None), "está bloqueada sin tipo, total en moneda original"),
])
def test_what_keeps_a_credit_note_from_being_locked(note, sale, words):
    assert words in credit_note_lock_problem(note, sale)


def test_a_peso_credit_note_is_compared_in_pesos():
    sale = _document(invoice_type="C", currency="ARS", total_original=None, fx_rate=None, total_ars=Decimal("1000.00"))
    note = _note(invoice_type="C", currency="ARS", total_original=None, fx_rate=None, total_ars=Decimal("1000.00"))
    assert credit_note_lock_problem(note, sale) is None
    partial = _note(invoice_type="C", currency="ARS", total_original=None, fx_rate=None, total_ars=Decimal("400.00"))
    assert "anulaciones totales" in credit_note_lock_problem(partial, sale)


def test_amounts_from_the_api_schema_compare_as_money():
    # The API schema carries floats: 2378.54 must equal Decimal("2378.54")
    assert credit_note_lock_problem(_note(total_original=2378.54), _document()) is None


def test_what_a_credit_note_may_point_at():
    assert link_problem(_document(), already_cancelled=False) is None
    assert "ya tiene una nota de crédito" in link_problem(_document(), already_cancelled=True)
    assert "no otra nota de crédito" in link_problem(_note(), already_cancelled=False)


# --- Parser (on text: no PDF needed) ----------------------------------------

def _parser(text: str) -> InvoiceParser:
    parser = InvoiceParser(b"")
    parser.text = text
    return parser


CREDIT_NOTE_E = """ORIGINAL
NOTA DE CRÉDITO POR OPERACIONES
DE EXPORTACIÓN E
COD. 21
Compr. Nro: 00002-00000001
Fecha de Emisión: 04/05/2026
Divisa: USD - Dólar Estadounidense Fac E: 00002-00000003
Importe Total: USD 2378,54
Tipo de Cambio: 1391.000000
"""


def test_parser_recognizes_an_export_credit_note_and_its_invoice():
    parser = _parser(CREDIT_NOTE_E)
    assert parser._extract_document_kind() == CREDIT_NOTE
    assert parser._extract_cancelled_number() == SALE_NUMBER
    assert parser._extract_invoice_type() == "E"  # the letter of the invoices it cancels
    assert parser._extract_invoice_number() == NOTE_NUMBER


@pytest.mark.parametrize("code, letter", [("3", "A"), ("008", "B"), ("13", "C"), ("021", "E")])
def test_parser_reads_credit_note_codes(code, letter):
    parser = _parser(f"COD. {code}\nComp. Nro: 00000001")
    assert (parser._extract_document_kind(), parser._extract_invoice_type()) == (CREDIT_NOTE, letter)


@pytest.mark.parametrize("code, letter", [("1", "A"), ("006", "B"), ("011", "C"), ("19", "E")])
def test_parser_keeps_invoices_as_invoices(code, letter):
    parser = _parser(f"FACTURA\nCOD. {code}\nFac E: 00002-00000003")
    assert (parser._extract_document_kind(), parser._extract_invoice_type()) == (INVOICE, letter)
    assert parser._extract_cancelled_number() is None  # only a credit note names the invoice it cancels


def test_parser_falls_back_to_the_title_without_a_code():
    assert _parser("Nota de Crédito C\nFactura C: 00003-00000007")._extract_document_kind() == CREDIT_NOTE
    assert _parser("Nota de Crédito C\nFactura C: 00003-00000007")._extract_cancelled_number() == "00003-00000007"
    assert _parser("FACTURA C")._extract_document_kind() == INVOICE


def test_the_new_fields_do_not_change_the_confidence():
    parser = _parser(CREDIT_NOTE_E)
    parser._extract_document_kind()
    parser._extract_cancelled_number()
    assert parser.confidence == {}  # only the scored fields feed the average


# --- API --------------------------------------------------------------------

def _upload(client, text: str | None = None) -> str:
    content = minimal_pdf(text or str(uuid.uuid4()))
    resp = client.post("/api/invoices/upload", files={"file": ("t.pdf", content, "application/pdf")})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _put(client, invoice_id: str, **fields):
    return client.put(f"/api/invoices/{invoice_id}", json=fields)


def _sale(client, *, number: str = SALE_NUMBER, days_ago: int = 20, lock: bool = True, **overrides) -> str:
    invoice_id = _upload(client)
    resp = _put(client, invoice_id, issue_date=_day(days_ago), invoice_number=number, **(USD_SALE | overrides))
    assert resp.status_code == 200, resp.text
    if lock:
        assert client.post(f"/api/invoices/{invoice_id}/lock").status_code == 200
    return invoice_id


def _credit_note(client, sale_id: str | None, *, days_ago: int = 10, lock: bool = False, **overrides) -> str:
    note_id = _upload(client)
    fields = {"document_kind": CREDIT_NOTE, "issue_date": _day(days_ago), "invoice_number": NOTE_NUMBER,
              **USD_SALE, **overrides}
    if sale_id is not None:
        fields["cancels_invoice_id"] = sale_id
    resp = _put(client, note_id, **fields)
    assert resp.status_code == 200, resp.text
    if lock:
        resp = client.post(f"/api/invoices/{note_id}/lock")
        assert resp.status_code == 200, resp.text
    return note_id


def test_a_credit_note_and_its_invoice_point_at_each_other(client):
    sale_id = _sale(client)
    note_id = _credit_note(client, sale_id)

    note = client.get(f"/api/invoices/{note_id}").json()
    assert (note["document_kind"], note["cancels_invoice_id"]) == (CREDIT_NOTE, sale_id)
    assert (note["cancels"]["id"], note["cancels"]["invoice_number"]) == (sale_id, SALE_NUMBER)
    assert note["cancelled_by"] is None and note["missing_lock_fields"] == []

    sale = client.get(f"/api/invoices/{sale_id}").json()
    assert (sale["document_kind"], sale["cancels"]) == (INVOICE, None)
    assert (sale["cancelled_by"]["id"], sale["cancelled_by"]["locked_at"]) == (note_id, None)

    listed = {inv["id"]: inv for inv in client.get("/api/invoices").json()["invoices"]}
    assert listed[sale_id]["cancelled_by"]["invoice_number"] == NOTE_NUMBER
    assert listed[note_id]["cancels"]["invoice_number"] == SALE_NUMBER


def test_an_unlinked_credit_note_cannot_be_locked(client):
    note_id = _credit_note(client, None)
    assert client.get(f"/api/invoices/{note_id}").json()["missing_lock_fields"] == ["cancels_invoice_id"]
    resp = client.post(f"/api/invoices/{note_id}/lock")
    assert resp.status_code == 422
    assert "factura que anula" in resp.json()["detail"]


def test_locking_a_credit_note_marks_its_invoice_cancelled(client):
    sale_id = _sale(client)
    note_id = _credit_note(client, sale_id, lock=True)
    assert client.get(f"/api/invoices/{note_id}").json()["locked_at"] is not None
    assert client.get(f"/api/invoices/{sale_id}").json()["cancelled_by"]["locked_at"] is not None


def test_a_credit_note_waits_for_its_invoice_to_be_locked(client):
    sale_id = _sale(client, lock=False)
    note_id = _credit_note(client, sale_id)
    resp = client.post(f"/api/invoices/{note_id}/lock")
    assert resp.status_code == 422
    assert resp.json()["detail"] == (
        "No se puede bloquear: Bloqueá primero la factura 00002-00000003: una nota de crédito solo anula una "
        "factura bloqueada."
    )
    assert client.post(f"/api/invoices/{sale_id}/lock").status_code == 200
    assert client.post(f"/api/invoices/{note_id}/lock").status_code == 200


def test_a_partial_credit_note_is_refused_when_locking(client, db_session):
    sale_id = _sale(client)
    note_id = _credit_note(client, sale_id, total_original=1000.00, total_ars=1391000.00)
    resp = client.post(f"/api/invoices/{note_id}/lock")
    assert resp.status_code == 422
    assert "solo registra anulaciones totales" in resp.json()["detail"]
    assert db_session.get(Invoice, note_id).locked_at is None


def test_a_credit_note_cannot_be_dated_before_its_invoice(client):
    sale_id = _sale(client, days_ago=10)
    note_id = _credit_note(client, sale_id, days_ago=11)
    resp = client.post(f"/api/invoices/{note_id}/lock")
    assert resp.status_code == 422 and "fecha anterior" in resp.json()["detail"]


def test_what_a_credit_note_cannot_point_at(client):
    sale_id = _sale(client)
    first = _credit_note(client, sale_id)
    second = _credit_note(client, None)

    taken = _put(client, second, cancels_invoice_id=sale_id)
    assert (taken.status_code, taken.json()["detail"]) == (422, "Esa factura ya tiene una nota de crédito.")
    another_note = _put(client, second, cancels_invoice_id=first)
    assert another_note.status_code == 422 and "no otra nota de crédito" in another_note.json()["detail"]
    itself = _put(client, second, cancels_invoice_id=second)
    assert itself.status_code == 422 and "a sí misma" in itself.json()["detail"]
    unknown = _put(client, second, cancels_invoice_id=str(uuid.uuid4()))
    assert (unknown.status_code, unknown.json()["detail"]) == (422, "No existe la factura que querés anular.")
    assert client.get(f"/api/invoices/{second}").json()["cancels_invoice_id"] is None


def test_only_a_credit_note_carries_the_link(client):
    sale_id = _sale(client)
    other = _sale(client, number="00002-00000004", lock=False)
    resp = _put(client, other, cancels_invoice_id=sale_id)
    assert (resp.status_code, resp.json()["detail"]) == (422, "Solo una nota de crédito puede anular una factura.")
    assert _put(client, other, document_kind="recibo").status_code == 422  # not a known kind


def test_an_invoice_with_a_credit_note_cannot_become_one(client):
    sale_id = _sale(client, lock=False)
    _credit_note(client, sale_id)
    resp = _put(client, sale_id, document_kind=CREDIT_NOTE)
    assert resp.status_code == 422 and "tiene una nota de crédito que la anula" in resp.json()["detail"]


def test_turning_a_credit_note_back_into_an_invoice_clears_the_link(client):
    sale_id = _sale(client)
    note_id = _credit_note(client, sale_id)
    body = _put(client, note_id, document_kind=INVOICE).json()
    assert (body["document_kind"], body["cancels_invoice_id"], body["cancels"]) == (INVOICE, None, None)
    assert client.get(f"/api/invoices/{sale_id}").json()["cancelled_by"] is None


def test_a_credit_note_can_be_unlinked_and_linked_again(client):
    sale_id = _sale(client)
    note_id = _credit_note(client, sale_id)
    assert _put(client, note_id, cancels_invoice_id=None).json()["cancels"] is None
    assert _put(client, note_id, cancels_invoice_id=sale_id).json()["cancels"]["id"] == sale_id
    # Saving other fields leaves the link alone, and sending the same link again is fine
    assert _put(client, note_id, notes="anula la 3").json()["cancels_invoice_id"] == sale_id
    assert _put(client, note_id, cancels_invoice_id=sale_id).status_code == 200


def test_an_invoice_with_a_credit_note_cannot_be_deleted(client):
    sale_id = _sale(client, lock=False)
    note_id = _credit_note(client, sale_id)
    resp = client.delete(f"/api/invoices/{sale_id}")
    assert resp.status_code == 400 and "nota de crédito asociada" in resp.json()["detail"]
    assert client.delete(f"/api/invoices/{note_id}").status_code == 200
    assert client.get(f"/api/invoices/{sale_id}").json()["cancelled_by"] is None
    assert client.delete(f"/api/invoices/{sale_id}").status_code == 200


def test_the_database_allows_one_credit_note_per_invoice(client, db_session):
    sale_id = _sale(client)
    for _ in range(2):
        file = StoredFile(id=str(uuid.uuid4()), relative_path=f"invoices/x/{uuid.uuid4()}.pdf", sha256="0" * 64,
                          mime_type="application/pdf", byte_size=1)
        db_session.add(file)
        db_session.add(Invoice(id=str(uuid.uuid4()), status="UPLOADED", stored_file_id=file.id,
                               document_kind=CREDIT_NOTE, cancels_invoice_id=sale_id))
    with pytest.raises(IntegrityError, match="uq_invoice_cancels_invoice_id"):
        db_session.flush()
    db_session.rollback()


def test_the_database_refuses_a_link_on_an_invoice(client, db_session):
    sale_id = _sale(client)
    file = StoredFile(id=str(uuid.uuid4()), relative_path=f"invoices/x/{uuid.uuid4()}.pdf", sha256="0" * 64,
                      mime_type="application/pdf", byte_size=1)
    db_session.add(file)
    db_session.add(Invoice(id=str(uuid.uuid4()), status="UPLOADED", stored_file_id=file.id,
                           cancels_invoice_id=sale_id))
    with pytest.raises(IntegrityError, match="valid_invoice_cancels_kind"):
        db_session.flush()
    db_session.rollback()


def test_an_uploaded_credit_note_is_read_as_one(client):
    note_id = _upload(client, "NOTA DE CREDITO COD. 21 Fac E: 00002-00000003")
    attempt = client.get(f"/api/invoices/{note_id}/parse-attempts").json()[0]
    assert attempt["extracted_data"]["document_kind"] == CREDIT_NOTE
    assert attempt["extracted_data"]["cancels_number"] == SALE_NUMBER
    # What the document is, is saved right away; its values wait for the review
    saved = client.get(f"/api/invoices/{note_id}").json()
    assert (saved["document_kind"], saved["cancels_invoice_id"], saved["invoice_number"]) == (CREDIT_NOTE, None, None)
    assert client.get(f"/api/invoices/{_upload(client)}").json()["document_kind"] == INVOICE


def test_an_uploaded_credit_note_cannot_be_locked_as_income(client):
    """Typing the fields by hand, without touching "Documento", must not lock it as a sale."""
    note_id = _upload(client, "NOTA DE CREDITO COD. 13 Fac C: 00003-00000007")
    saved = _put(client, note_id, issue_date=_day(3), invoice_type="C", invoice_number="00003-00000002",
                 currency="ARS", total_ars=1000.0)
    assert saved.status_code == 200, saved.text
    refused = client.post(f"/api/invoices/{note_id}/lock")
    assert refused.status_code == 422 and "factura que anula" in refused.json()["detail"]
    assert client.get(f"/api/invoices/{note_id}").json()["locked_at"] is None
    # The parser is not the authority: the user can still say it is an invoice
    assert _put(client, note_id, document_kind=INVOICE).json()["document_kind"] == INVOICE
    assert client.post(f"/api/invoices/{note_id}/lock").status_code == 200


# --- The Monotributo figures and the exports --------------------------------

def _exclusion(client) -> dict:
    return client.get("/api/monotributo/usage").json()["windows"]["exclusion"]


def test_a_locked_credit_note_takes_its_invoice_out_of_the_totals(client, category_version):
    sale_id = _sale(client)
    _sale(client, number="00002-00000004", days_ago=15, total_original=100.00, total_ars=139100.00)
    before = _exclusion(client)
    assert (before["locked_total_ars"], before["locked_count"], before["cancelled_count"]) == ("3447649.14", 2, 0)

    note_id = _credit_note(client, sale_id)  # not locked yet: nothing changes
    waiting = _exclusion(client)
    assert (waiting["locked_total_ars"], waiting["pending_count"], waiting["cancelled_count"]) == ("3447649.14", 0, 0)

    assert client.post(f"/api/invoices/{note_id}/lock").status_code == 200
    after = _exclusion(client)
    assert (after["locked_total_ars"], after["locked_count"], after["cancelled_count"]) == ("139100.00", 1, 1)


def test_the_accountant_exports_show_the_cancellation(client, category_version):
    sale_id = _sale(client)
    _sale(client, number="00002-00000004", days_ago=15, total_original=100.00, total_ars=139100.00)
    _credit_note(client, sale_id, lock=True)

    workbook = load_workbook(io.BytesIO(client.get("/api/reports/excel").content))
    rows = {(row[12], row[1]): row for row in workbook["Invoices"].iter_rows(min_row=2, values_only=True)}
    sale, note, other = (rows[key] for key in (
        ("Factura", SALE_NUMBER), ("Nota de crédito", NOTE_NUMBER), ("Factura", "00002-00000004")
    ))
    assert (sale[9], sale[13]) == ("Anulada", NOTE_NUMBER)
    assert (note[9], note[13]) == ("Anula", SALE_NUMBER)
    assert (other[9], other[13]) == ("Sí", None)

    monthly = [row for row in workbook["Monthly Breakdown"].iter_rows(min_row=2, values_only=True) if row[0]]
    assert sum(row[1] for row in monthly) == 1  # one invoice counts; the cancelled pair doesn't
    assert Decimal(str(monthly[-1][3])) == Decimal("139100.00")

    # One row per window, the exclusion window first: both documents are from the last weeks
    cancelled = [
        row[1] for row in workbook["Summary"].iter_rows(values_only=True)
        if row[0] == "Anuladas por nota de crédito (no suman)"
    ]
    assert len(cancelled) == 3 and cancelled[0] == 1

    names = zipfile.ZipFile(io.BytesIO(client.get("/api/reports/zip").content)).namelist()
    pdfs = sorted(name.split("/")[-1].split("_")[1] for name in names if name.endswith(".pdf"))
    assert pdfs == ["00002-00000003", "00002-00000004", "NC-00002-00000001"]


def test_the_backup_keeps_the_link(client):
    sale_id = _sale(client)
    note_id = _credit_note(client, sale_id, lock=True)
    backup = zipfile.ZipFile(io.BytesIO(client.get("/api/reports/backup").content))
    data = {inv["id"]: inv for inv in json.loads(backup.read("data/invoices.json"))}
    assert (data[note_id]["document_kind"], data[note_id]["cancels_invoice_id"]) == (CREDIT_NOTE, sale_id)
    assert (data[sale_id]["document_kind"], data[sale_id]["cancels_invoice_id"]) == (INVOICE, None)
    assert any(name.endswith(f"_NC-{NOTE_NUMBER}.pdf") for name in backup.namelist())
