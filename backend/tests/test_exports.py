"""
Export edge cases: no invoices, unlocked invoices, PDFs missing from storage,
and a PDF that no longer matches its hash.

Unit tests drive the ZIP generators with LocalStorage in a temp directory;
API tests go through /api/reports on Postgres.
"""
import io
import json
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.main import app
from app.models import Invoice, StoredFile, UserSettings
from app.services.storage import LocalStorage, StorageIntegrityError, sha256_hex
from app.services.usage import rolling_window
from app.services.zip_export import BackupExportGenerator, ZipExportGenerator
from app.settings import settings
from tests.conftest import minimal_pdf

TODAY = date(2026, 12, 13)


def _settings() -> UserSettings:
    return UserSettings(company_name=None, current_category=None, income_type="services")


def _invoice(storage: LocalStorage, number: str, *, store: bool = True, locked: bool = True):
    """Transient invoice + stored file; the PDF is written to storage when `store`."""
    content = minimal_pdf(number)
    key = f"invoices/2026/11/{uuid.uuid4()}.pdf"
    if store:
        storage.put(key, content, "application/pdf")
    sf = StoredFile(id=str(uuid.uuid4()), relative_path=key, sha256=sha256_hex(content),
                    mime_type="application/pdf", byte_size=len(content))
    inv = Invoice(
        id=str(uuid.uuid4()), status="PARSED", invoice_type="E", invoice_number=number,
        issue_date="2026-11-30", client_name="Client", currency="ARS", total_ars=Decimal("1000.00"),
        locked_at=datetime(2026, 12, 1) if locked else None, stored_file_id=sf.id,
    )
    return inv, sf


def _zip(invoices, stored_files, storage) -> ZipExportGenerator:
    date_from, date_to = rolling_window(TODAY)
    return ZipExportGenerator(invoices=invoices, stored_files=stored_files, user_settings=_settings(),
                              date_from=date_from, date_to=date_to, storage=storage)


def _names(data: io.BytesIO) -> set[str]:
    return set(zipfile.ZipFile(data).namelist())


def _read(data: io.BytesIO, name: str) -> str:
    return zipfile.ZipFile(data).read(name).decode()


# --- Unit: generators -------------------------------------------------------

def test_rolling_window_is_365_days_inclusive():
    assert rolling_window(TODAY) == (date(2025, 12, 13), TODAY)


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
    assert _names(out) == {"data/invoices.json", "README.txt"}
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


def _fill(client, invoice_id: str, number: str) -> None:
    resp = client.put(f"/api/invoices/{invoice_id}", json={
        "issue_date": (date.today() - timedelta(days=5)).isoformat(),
        "invoice_type": "C", "invoice_number": number, "client_name": "Client",
        "currency": "ARS", "total_ars": 1000.00,
    })
    assert resp.status_code == 200, resp.text


def _locked_invoice(client, number: str) -> str:
    invoice_id = _upload(client)
    _fill(client, invoice_id, number)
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
