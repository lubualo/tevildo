"""
Public-internet hardening: input limits, validation at the boundaries,
generic error responses, and security headers.
"""
import pytest
from fastapi.testclient import TestClient

from app.api import invoices as invoices_api
from app.main import app
from app.services.arca_scraper import ARCAScraper
from tests.conftest import minimal_pdf


def _upload(client, content, content_type="application/pdf"):
    return client.post("/api/invoices/upload", files={"file": ("x.pdf", content, content_type)})


# --- Upload limits ------------------------------------------------------------

def test_upload_too_large(client):
    too_big = b"%PDF-" + b"0" * invoices_api.MAX_UPLOAD_BYTES
    resp = _upload(client, too_big)
    assert resp.status_code == 413
    assert "4 MB" in resp.json()["detail"]


def test_upload_empty(client):
    assert _upload(client, b"").status_code == 400


def test_upload_requires_pdf_signature(client):
    # Declared as PDF, but the bytes are not a PDF
    resp = _upload(client, b"<html>not a pdf</html>")
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Solo se aceptan archivos PDF."


def test_upload_at_limit_is_accepted(client):
    pdf = minimal_pdf()
    padded = pdf + b"\n" * (invoices_api.MAX_UPLOAD_BYTES - len(pdf))
    assert _upload(client, padded).status_code == 200


# --- Field validation -----------------------------------------------------------

@pytest.fixture
def invoice_id(client):
    return _upload(client, minimal_pdf()).json()["id"]


@pytest.mark.parametrize("payload", [
    {"total_ars": 1e11},                      # exceeds Numeric(12,2)
    {"total_original": -5},
    {"fx_rate": 1_000_000},                   # exceeds Numeric(10,4)
    {"issue_date": "2025-01-01T10:00:00"},    # timestamp, not a date
    {"issue_date": "2025-02-30"},             # not a real date
    {"fx_date": "01/02/2025"},
    {"currency": "BTC"},
    {"invoice_type": "Z"},
    {"client_name": "x" * 256},
    {"notes": "x" * 5001},
    {"invoice_number": "1" * 33},
])
def test_invoice_update_rejects_bad_input(client, invoice_id, payload):
    resp = client.put(f"/api/invoices/{invoice_id}", json=payload)
    assert resp.status_code == 422, (payload, resp.text)


def test_invoice_update_accepts_max_values(client, invoice_id):
    resp = client.put(f"/api/invoices/{invoice_id}", json={
        "total_ars": 9_999_999_999.99,
        "fx_rate": 999_999.999999,
        "issue_date": "2025-06-30",
        "client_name": "  Trimmed Client  ",
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["client_name"] == "Trimmed Client"


@pytest.mark.parametrize("query", ["limit=0", "limit=501", "skip=-1", "limit=abc"])
def test_list_pagination_bounds(client, query):
    assert client.get(f"/api/invoices?{query}").status_code == 422


@pytest.mark.parametrize("payload", [
    {"current_category": "Z"},
    {"income_type": "other"},
    {"company_name": "x" * 256},
])
def test_settings_validation(client, payload):
    assert client.put("/api/settings", json=payload).status_code == 422


# --- Error responses ------------------------------------------------------------

def test_unhandled_error_is_generic(client, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("secret internal detail /app/data/invoices")

    monkeypatch.setattr(invoices_api.InvoiceParser, "parse", boom)  # handled: upload still works
    assert _upload(client, minimal_pdf()).status_code == 200

    @app.get("/api/__test_boom__")
    def _boom():
        raise RuntimeError("secret internal detail /app/data/invoices")

    try:
        raw = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
        raw.cookies = client.cookies
        resp = raw.get("/api/__test_boom__")
        assert resp.status_code == 500
        assert resp.json() == {"detail": "Internal server error"}
        assert "secret" not in resp.text and "/app/" not in resp.text
    finally:
        app.router.routes = [r for r in app.router.routes if getattr(r, "path", "") != "/api/__test_boom__"]


def test_arca_failure_is_generic(client, monkeypatch):
    def fail(self):
        raise ConnectionError("dns failure for internal-host:1234")

    monkeypatch.setattr(ARCAScraper, "scrape", fail)
    resp = client.post("/api/monotributo/categories/update")
    assert resp.status_code == 502
    assert "internal-host" not in resp.text


# --- Headers --------------------------------------------------------------------

def test_security_headers(client):
    resp = client.get("/api/invoices")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["x-frame-options"] == "SAMEORIGIN"
    assert resp.headers["cache-control"] == "no-store"


def test_no_cors(client):
    resp = client.get("/api/invoices", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in resp.headers
