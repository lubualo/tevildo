"""
Exports: the accountant Excel/ZIP cover the Monotributo windows (summary
blocks, membership columns, README), plus edge cases: no invoices, unlocked
invoices, PDFs missing from storage, and a PDF that no longer matches its hash.

Unit tests drive the ZIP generators with LocalStorage in a temp directory;
API tests go through /api/reports on Postgres.
"""
import io
import json
import uuid
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.main import app
from app.models import Invoice, StoredFile, UserSettings
from app.services.excel_report import ExcelReportGenerator
from app.services.monotributo_status import CategoryTable, Profile, build_status
from app.services.storage import LocalStorage, StorageIntegrityError, sha256_hex
from app.services.windows import argentina_today, monotributo_windows
from app.services.zip_export import BackupExportGenerator, ZipExportGenerator
from app.settings import settings
from tests.conftest import minimal_pdf

TODAY = date(2026, 12, 13)


def _settings() -> UserSettings:
    return UserSettings(company_name=None, current_category=None, income_type="services")


def _status(invoices=(), tables=()):
    profile = Profile(company_name="Test SA", current_category="D", income_type="services", activity_start_date=None)
    return build_status(TODAY, profile, list(invoices), list(tables))


def _invoice(storage: LocalStorage, number: str, *, store: bool = True, locked: bool = True,
             issue_date: str = "2026-11-30", total: str = "1000.00"):
    """Transient invoice + stored file; the PDF is written to storage when `store`."""
    content = minimal_pdf(number)
    key = f"invoices/2026/11/{uuid.uuid4()}.pdf"
    if store:
        storage.put(key, content, "application/pdf")
    sf = StoredFile(id=str(uuid.uuid4()), relative_path=key, sha256=sha256_hex(content),
                    mime_type="application/pdf", byte_size=len(content))
    inv = Invoice(
        id=str(uuid.uuid4()), status="PARSED", invoice_type="E", invoice_number=number,
        issue_date=issue_date, client_name="Client", currency="ARS", total_ars=Decimal(total),
        locked_at=datetime(2026, 12, 1) if locked else None, stored_file_id=sf.id,
    )
    return inv, sf


def _zip(invoices, stored_files, storage) -> ZipExportGenerator:
    return ZipExportGenerator(invoices=invoices, stored_files=stored_files, status=_status(invoices), storage=storage)


def _names(data: io.BytesIO) -> set[str]:
    return set(zipfile.ZipFile(data).namelist())


def _read(data: io.BytesIO, name: str) -> str:
    return zipfile.ZipFile(data).read(name).decode()


# --- Unit: generators -------------------------------------------------------

def _summary(workbook) -> dict[str, dict]:
    """Summary sheet blocks: {block title: {label: value}}."""
    titles = {w.label for w in monotributo_windows(TODAY).all()}
    blocks, current = {}, None
    for label, value, *_ in workbook["Summary"].iter_rows(values_only=True):
        if label in titles:
            current = blocks.setdefault(label, {})
        elif label is None:
            current = None
        elif current is not None:
            current[label] = value
    return blocks


def test_excel_has_one_block_per_window_and_membership_columns(tmp_path):
    storage = LocalStorage(tmp_path)
    in_all, _ = _invoice(storage, "00002-00000011", issue_date="2026-11-30", total="0.10")
    last_only, _ = _invoice(storage, "00002-00000001", issue_date="2025-07-01", total="0.20")
    k = {letter: Decimal(1000 * (i + 1)) for i, letter in enumerate("ABCDEFGHIJK")}
    status = _status([in_all, last_only], [CategoryTable("t", date(2025, 1, 1), k)])

    wb = load_workbook(ExcelReportGenerator([last_only, in_all], status).generate())

    blocks = _summary(wb)
    assert list(blocks) == [
        "Exclusión: últimos 12 meses (01/12/2025–13/12/2026)",
        "Recategorización en curso (ene–dic 2026)",
        "Última recategorización (jul 2025–jun 2026)",
    ]
    exclusion, current, last = blocks.values()
    assert Decimal(str(exclusion["Total facturas bloqueadas"])) == Decimal("0.10")
    assert exclusion["Límite categoría K"] == 11000 and exclusion["Estado"] == "Sin riesgo"
    assert current["Facturas bloqueadas"] == 1 and current["Categoría proyectada"] == "A"
    assert Decimal(str(last["Total facturas bloqueadas"])) == Decimal("0.20")

    rows = [r for r in wb["Invoices"].iter_rows(min_row=2, values_only=True)]
    assert [(r[1], r[9], r[10], r[11]) for r in rows] == [
        ("00002-00000001", "No", "No", "Sí"),
        ("00002-00000011", "Sí", "Sí", "No"),
    ]


def test_accountant_zip_readme_has_the_window_summary(tmp_path):
    storage = LocalStorage(tmp_path)
    inv, sf = _invoice(storage, "00002-00000011", total="1885875.00")
    readme = _read(_zip([inv], {inv.id: sf}, storage).generate(), "README.txt")
    assert "Exclusión: últimos 12 meses (01/12/2025–13/12/2026)" in readme
    assert "Recategorización en curso (ene–dic 2026)" in readme
    assert "Total facturas bloqueadas: ARS 1.885.875,00" in readme
    assert "1 locked invoices and credit notes issued 01/07/2025 - 31/12/2026" in readme


def test_accountant_zip_with_no_invoices(tmp_path):
    out = _zip([], {}, LocalStorage(tmp_path)).generate()
    assert _names(out) == {"report.xlsx", "README.txt"}
    assert "Missing PDFs" not in _read(out, "README.txt")


def test_accountant_zip_lists_missing_pdf_and_exports_the_rest(tmp_path):
    storage = LocalStorage(tmp_path)
    present, present_sf = _invoice(storage, "00002-00000001")
    missing, missing_sf = _invoice(storage, "00002-00000002", store=False)
    gen = _zip([present, missing], {present.id: present_sf, missing.id: missing_sf}, storage)

    out = gen.generate()

    pdfs = [n for n in _names(out) if n.endswith(".pdf")]
    assert pdfs == ["2026-11/2026-11-30_00002-00000001_Client.pdf"]
    readme = _read(out, "README.txt")
    assert "Missing PDFs" in readme
    assert f"00002-00000002 (2026-11-30), invoice id {missing.id}" in readme
    assert "00002-00000001" not in readme.split("Missing PDFs")[1]


def test_accountant_zip_aborts_on_hash_mismatch(tmp_path):
    storage = LocalStorage(tmp_path)
    inv, sf = _invoice(storage, "00002-00000001")
    (tmp_path / sf.relative_path).write_bytes(b"%PDF-tampered")

    with pytest.raises(StorageIntegrityError):
        _zip([inv], {inv.id: sf}, storage).generate()


def test_backup_with_no_invoices(tmp_path):
    out = BackupExportGenerator([], {}, None, LocalStorage(tmp_path), TODAY).generate()
    assert _names(out) == {"data/invoices.json", "data/templates.json", "data/arca_issuances.json", "README.txt"}
    assert json.loads(_read(out, "data/invoices.json")) == []


def test_backup_lists_missing_pdf(tmp_path):
    storage = LocalStorage(tmp_path)
    inv, sf = _invoice(storage, "00002-00000005", store=False, locked=False)

    out = BackupExportGenerator([inv], {inv.id: sf}, _settings(), storage, TODAY).generate()

    assert not [n for n in _names(out) if n.endswith(".pdf")]
    assert [r["id"] for r in json.loads(_read(out, "data/invoices.json"))] == [inv.id]
    assert f"00002-00000005 (2026-11-30), invoice id {inv.id}" in _read(out, "README.txt")


# --- API: /api/reports ------------------------------------------------------

def _upload(client) -> str:
    resp = client.post("/api/invoices/upload",
                       files={"file": ("t.pdf", minimal_pdf(str(uuid.uuid4())), "application/pdf")})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _fill(client, invoice_id: str, number: str, issue_date: str | None = None) -> None:
    resp = client.put(f"/api/invoices/{invoice_id}", json={
        "issue_date": issue_date or (argentina_today() - timedelta(days=5)).isoformat(),
        "invoice_type": "C", "invoice_number": number, "client_name": "Client",
        "currency": "ARS", "total_ars": 1000.00,
    })
    assert resp.status_code == 200, resp.text


def _locked_invoice(client, number: str, issue_date: str | None = None) -> str:
    invoice_id = _upload(client)
    _fill(client, invoice_id, number, issue_date)
    assert client.post(f"/api/invoices/{invoice_id}/lock").status_code == 200
    return invoice_id


def _excel_invoice_numbers(content: bytes) -> list[str]:
    sheet = load_workbook(io.BytesIO(content))["Invoices"]
    return [row[1] for row in sheet.iter_rows(min_row=2, values_only=True) if row[1]]


def test_exports_with_no_invoices(client):
    excel = client.get("/api/reports/excel")
    assert excel.status_code == 200
    assert _excel_invoice_numbers(excel.content) == []

    acc = client.get("/api/reports/zip")
    assert acc.status_code == 200
    assert _names(io.BytesIO(acc.content)) == {"report.xlsx", "README.txt"}

    backup = client.get("/api/reports/backup")
    assert backup.status_code == 200
    assert json.loads(_read(io.BytesIO(backup.content), "data/invoices.json")) == []


def test_accountant_exports_cover_the_windows(client):
    """Invoices of the last recategorization count; older ones don't (API, real today)."""
    windows = monotributo_windows(argentina_today())
    last_start = windows.last_recategorization.date_from
    _locked_invoice(client, "00002-00000001", issue_date=last_start.isoformat())
    _locked_invoice(client, "00002-00000002", issue_date=(last_start - timedelta(days=1)).isoformat())
    _locked_invoice(client, "00002-00000003")

    assert _excel_invoice_numbers(client.get("/api/reports/excel").content) == ["00002-00000001", "00002-00000003"]
    acc = io.BytesIO(client.get("/api/reports/zip").content)
    assert len([n for n in _names(acc) if n.endswith(".pdf")]) == 2


def test_unlocked_invoices_only_in_backup(client):
    _locked_invoice(client, "00002-00000001")
    unlocked = _upload(client)
    _fill(client, unlocked, "00002-00000002")

    assert _excel_invoice_numbers(client.get("/api/reports/excel").content) == ["00002-00000001"]

    acc = io.BytesIO(client.get("/api/reports/zip").content)
    pdfs = [n for n in _names(acc) if n.endswith(".pdf")]
    assert len(pdfs) == 1 and "00002-00000001" in pdfs[0]

    backup = io.BytesIO(client.get("/api/reports/backup").content)
    numbers = {r["invoice_number"] for r in json.loads(_read(backup, "data/invoices.json"))}
    assert numbers == {"00002-00000001", "00002-00000002"}
    assert len([n for n in _names(backup) if n.endswith(".pdf")]) == 2


def test_missing_pdf_is_listed_in_both_zips(client, db_session):
    invoice_id = _locked_invoice(client, "00002-00000009")
    sf = db_session.get(StoredFile, db_session.get(Invoice, invoice_id).stored_file_id)
    (settings.tevildo_data_dir / sf.relative_path).unlink()

    for path in ("/api/reports/zip", "/api/reports/backup"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        out = io.BytesIO(resp.content)
        assert not [n for n in _names(out) if n.endswith(".pdf")], path
        assert f"00002-00000009 (" in _read(out, "README.txt"), path
        assert f"invoice id {invoice_id}" in _read(out, "README.txt"), path


def test_tampered_pdf_fails_the_export_with_a_generic_error(client, db_session):
    invoice_id = _locked_invoice(client, "00002-00000010")
    sf = db_session.get(StoredFile, db_session.get(Invoice, invoice_id).stored_file_id)
    (settings.tevildo_data_dir / sf.relative_path).write_bytes(b"%PDF-tampered")

    raw = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    raw.cookies = client.cookies
    for path in ("/api/reports/zip", "/api/reports/backup"):
        resp = raw.get(path)
        assert resp.status_code == 500, path
        assert resp.json() == {"detail": "Internal server error"}
        assert sf.relative_path not in resp.text


@pytest.mark.parametrize("name, slug", [
    ("Ana Pérez", "ana-perez"), ("Muñoz & Cía S.A.", "munoz-cia-s-a"), (None, "tevildo"), ("—", "tevildo"),
])
def test_export_filenames_are_ascii(name, slug):
    """A header carries latin-1 at best: an accent in the company name used to break the download."""
    from app.api.reports import _company_slug

    assert _company_slug(name) == slug
