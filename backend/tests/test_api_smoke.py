"""
End-to-end smoke tests through the HTTP API on Postgres:
upload -> read -> update -> lock -> usage -> exports -> delete rules.
"""
import io
import zipfile
from datetime import timedelta

import pytest

from app.services.windows import argentina_today
from tests.conftest import minimal_pdf


def _upload(client, content: bytes = None, name: str = "test.pdf"):
    content = content or minimal_pdf()
    return client.post(
        "/api/invoices/upload",
        files={"file": (name, content, "application/pdf")},
    )


def test_health(client):
    assert client.get("/health").status_code == 200


def test_upload_rejects_non_pdf(client):
    resp = client.post(
        "/api/invoices/upload",
        files={"file": ("x.txt", b"hello", "text/plain")},
    )
    assert resp.status_code == 400


def test_invoice_lifecycle(client, category_version):
    resp = _upload(client)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    invoice_id = body["id"]
    assert len(body["file"]["sha256"]) == 64

    assert client.get(f"/api/invoices/{invoice_id}").status_code == 200
    listed = client.get("/api/invoices").json()
    assert listed["total"] == 1

    pdf = client.get(f"/api/invoices/{invoice_id}/pdf")
    assert pdf.status_code == 200
    assert pdf.content.startswith(b"%PDF-")

    issue = (argentina_today() - timedelta(days=10)).isoformat()
    resp = client.put(f"/api/invoices/{invoice_id}", json={
        "issue_date": issue,
        "invoice_type": "E",
        "invoice_number": "00001-00000077",
        "client_name": "Test Client",
        "currency": "USD",
        "total_original": 1000.00,
        "fx_rate": 1234.5678,
        "total_ars": 1234567.80,
        "fx_source": "Manual",
    })
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert updated["fx_date"] == issue  # fx_date follows issue_date (audit rule)
    assert updated["total_ars"] == pytest.approx(1234567.80)
    assert updated["fx_rate"] == pytest.approx(1234.5678)

    resp = client.post(f"/api/invoices/{invoice_id}/lock")
    assert resp.status_code == 200, resp.text
    assert resp.json()["locked_at"] is not None

    # Locked invoices are immutable
    assert client.put(f"/api/invoices/{invoice_id}", json={"notes": "x"}).status_code == 400
    assert client.post(f"/api/invoices/{invoice_id}/lock").status_code == 400

    usage = client.get("/api/monotributo/usage").json()
    exclusion = usage["windows"]["exclusion"]
    assert (exclusion["locked_count"], exclusion["locked_total_ars"]) == (1, "1234567.80")  # exact string
    assert usage["exclusion"]["status"] == "safe"
    assert [c["category_letter"] for c in usage["categories"]] == list("ABCDEFGHIJK")

    excel = client.get("/api/reports/excel")
    assert excel.status_code == 200
    assert excel.content[:2] == b"PK"

    for path in ("/api/reports/zip", "/api/reports/backup"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
        assert any(n.endswith(".pdf") for n in names), (path, names)


def test_unlocked_invoice_can_be_deleted(client):
    invoice_id = _upload(client).json()["id"]
    assert client.delete(f"/api/invoices/{invoice_id}").status_code == 200
    assert client.get(f"/api/invoices/{invoice_id}").status_code == 404


def test_settings_roundtrip(client):
    resp = client.put("/api/settings", json={
        "company_name": "Test SA",
        "current_category": "D",
        "income_type": "services",
    })
    assert resp.status_code == 200, resp.text
    got = client.get("/api/settings").json()
    assert got["company_name"] == "Test SA"
    assert got["current_category"] == "D"


def test_usage_counts_unlocked_invoices_as_pending(client, category_version):
    invoice_id = _upload(client).json()["id"]
    client.put(f"/api/invoices/{invoice_id}", json={
        "issue_date": argentina_today().isoformat(), "total_ars": 500.25, "currency": "ARS",
    })
    usage = client.get("/api/monotributo/usage").json()
    for window in ("exclusion", "current_recategorization"):
        totals = usage["windows"][window]
        assert (totals["locked_total_ars"], totals["pending_count"], totals["pending_total_ars"]) == (
            "0.00", 1, "500.25"
        )


def test_usage_without_a_category_table_is_404(client):
    assert client.get("/api/monotributo/usage").status_code == 404


def test_activity_start_date_roundtrip_and_validation(client):
    resp = client.put("/api/settings", json={"activity_start_date": "2026-02-02"})
    assert resp.status_code == 200 and resp.json()["activity_start_date"] == "2026-02-02"
    # Other updates leave it alone; an explicit null clears it
    client.put("/api/settings", json={"company_name": "Test SA"})
    assert client.get("/api/settings").json()["activity_start_date"] == "2026-02-02"
    assert client.put("/api/settings", json={"activity_start_date": None}).json()["activity_start_date"] is None

    tomorrow = (argentina_today() + timedelta(days=1)).isoformat()
    for bad in (tomorrow, "1990-01-01", "02/02/2026"):
        assert client.put("/api/settings", json={"activity_start_date": bad}).status_code == 422, bad


def test_issuer_fields_roundtrip(client):
    resp = client.put("/api/settings", json={"issuer_address": "  Av. Siempreviva 742, CABA ", "gross_income_id": "901-123456-7"})
    assert resp.status_code == 200, resp.text
    assert (resp.json()["issuer_address"], resp.json()["gross_income_id"]) == ("Av. Siempreviva 742, CABA", "901-123456-7")
    # Other updates leave them alone; blank or null clears them
    client.put("/api/settings", json={"company_name": "Test SA"})
    assert client.get("/api/settings").json()["issuer_address"] == "Av. Siempreviva 742, CABA"
    cleared = client.put("/api/settings", json={"issuer_address": "  ", "gross_income_id": None}).json()
    assert (cleared["issuer_address"], cleared["gross_income_id"]) == (None, None)
    assert client.put("/api/settings", json={"issuer_address": "x" * 301}).status_code == 422


def test_categories_current(client, category_version):
    resp = client.get("/api/monotributo/categories/current")
    assert resp.status_code == 200
