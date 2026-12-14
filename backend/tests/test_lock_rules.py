"""
API tests for lock integrity: only complete invoices can be locked, and a
locked invoice is permanent (no update, no delete).
"""
from datetime import date, timedelta

import pytest

from app.main import app
from app.models import Invoice, StoredFile
from app.services.storage import LocalStorage, get_storage
from tests.conftest import minimal_pdf

COMPLETE_USD = {
    "invoice_type": "E",
    "invoice_number": "00002-00000099",
    "client_name": "Test Client",
    "currency": "USD",
    "total_original": 1385.00,
    "fx_rate": 1534.0,
    "total_ars": 2124590.00,
}


@pytest.fixture
def api_storage(tmp_path):
    store = LocalStorage(tmp_path)
    app.dependency_overrides[get_storage] = lambda: store
    yield store


def _upload(client) -> str:
    resp = client.post("/api/invoices/upload", files={"file": ("t.pdf", minimal_pdf(), "application/pdf")})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _complete(client, invoice_id: str, **overrides) -> dict:
    payload = {"issue_date": (date.today() - timedelta(days=5)).isoformat(), **COMPLETE_USD, **overrides}
    resp = client.put(f"/api/invoices/{invoice_id}", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_new_invoice_reports_missing_lock_fields(client):
    invoice_id = _upload(client)
    body = client.get(f"/api/invoices/{invoice_id}").json()
    assert body["missing_lock_fields"] == ["issue_date", "invoice_type", "invoice_number", "currency", "total_ars"]
    listed = client.get("/api/invoices").json()["invoices"][0]
    assert listed["missing_lock_fields"] == body["missing_lock_fields"]


def test_locking_an_empty_invoice_is_refused(client, db_session):
    invoice_id = _upload(client)
    resp = client.post(f"/api/invoices/{invoice_id}/lock")
    assert resp.status_code == 422
    assert resp.json()["detail"] == (
        "No se puede bloquear: faltan datos (fecha de emisión, tipo, número, moneda, total en pesos). "
        "Completalos y guardá primero."
    )
    assert db_session.get(Invoice, invoice_id).locked_at is None


def test_foreign_currency_invoice_needs_exchange_rate(client):
    invoice_id = _upload(client)
    payload = {"issue_date": (date.today() - timedelta(days=5)).isoformat(),
               **{k: v for k, v in COMPLETE_USD.items() if k != "fx_rate"}}
    assert client.put(f"/api/invoices/{invoice_id}", json=payload).json()["missing_lock_fields"] == ["fx_rate"]
    resp = client.post(f"/api/invoices/{invoice_id}/lock")
    assert resp.status_code == 422
    assert "tipo de cambio" in resp.json()["detail"]


def test_complete_invoice_locks(client):
    invoice_id = _upload(client)
    assert _complete(client, invoice_id)["missing_lock_fields"] == []
    resp = client.post(f"/api/invoices/{invoice_id}/lock")
    assert resp.status_code == 200, resp.text
    assert resp.json()["locked_at"] is not None


def test_locked_invoice_cannot_be_deleted(client, api_storage, db_session):
    invoice_id = _upload(client)
    _complete(client, invoice_id)
    assert client.post(f"/api/invoices/{invoice_id}/lock").status_code == 200

    resp = client.delete(f"/api/invoices/{invoice_id}")
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Las facturas bloqueadas no se pueden eliminar."

    # Row, file record and stored PDF are all still there
    assert client.get(f"/api/invoices/{invoice_id}").json()["locked_at"] is not None
    stored = db_session.get(StoredFile, db_session.get(Invoice, invoice_id).stored_file_id)
    assert api_storage.exists(stored.relative_path)
    assert client.get(f"/api/invoices/{invoice_id}/pdf").status_code == 200


def test_unlocked_invoice_can_still_be_deleted(client, api_storage):
    invoice_id = _upload(client)
    _complete(client, invoice_id)
    assert client.delete(f"/api/invoices/{invoice_id}").status_code == 200
    assert client.get(f"/api/invoices/{invoice_id}").status_code == 404
