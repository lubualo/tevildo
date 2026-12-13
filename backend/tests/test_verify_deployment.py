"""
scripts/verify_deployment.py: comparison helpers (unit) and the full check
run against the API through TestClient (Next.js page redirects are faked
with httpx.MockTransport, since the test app has no frontend).
"""
from datetime import date, datetime, timedelta
from decimal import Decimal

import httpx
from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.models import Invoice, StoredFile
from app.settings import settings
from scripts import verify_deployment as vd
from tests.conftest import TEST_PASSWORD, TEST_USERNAME, minimal_pdf

ROW = {
    "id": "a", "status": "PARSED", "issue_date": "2026-11-30", "invoice_type": "E",
    "invoice_number": "00002-00000011", "client_name": "Deel Inc", "client_tax_id": None,
    "currency": "USD", "fx_date": "2026-11-30", "fx_source": None, "notes": None,
    "total_original": Decimal("1175.00"), "total_ars": Decimal("1885875.00"), "fx_rate": Decimal("1605.0000"),
    "locked_at": datetime(2026, 12, 13, 21, 5, 11, 496267),
}
API = {**ROW, "total_original": 1175.0, "total_ars": 1885875.0, "fx_rate": 1605.0,
       "locked_at": "2026-12-13T21:05:11.496267"}


# --- Unit -------------------------------------------------------------------

def test_identical_invoice_has_no_differences():
    assert vd.compare_invoice(ROW, API) == []


@pytest.mark.parametrize("changes, field", [
    ({"total_ars": 1885875.01}, "total_ars"),
    ({"fx_rate": 1605.0001}, "fx_rate"),
    ({"locked_at": None}, "locked_at"),
    ({"locked_at": "2026-12-13T21:05:11"}, "locked_at"),
    ({"invoice_number": "00002-00000012"}, "invoice_number"),
])
def test_invoice_differences_are_named(changes, field):
    assert vd.compare_invoice(ROW, {**API, **changes}) == [field]


def test_missing_and_extra_invoices_are_reported():
    exp = vd.Expected(invoices={"a": ROW}, sha256={}, rolling_ids=set(), rolling_total=Decimal(0),
                      company_name=None, current_category=None, category_version=None)
    problems = vd.compare_invoices(exp, [{**API, "id": "b", "invoice_number": "00002-00000099"}])
    assert problems == ["missing on the deployment: 00002-00000011", "only on the deployment: 00002-00000099"]


def _pages_client(status: int, location: str | None) -> httpx.Client:
    def handler(request):
        return httpx.Response(status, headers={"location": location} if location else {})
    return httpx.Client(base_url="https://example.test", transport=httpx.MockTransport(handler))


def test_pages_must_redirect_to_login():
    assert all(r.ok for r in vd.check_pages(_pages_client(307, "/login?next=%2Finvoices")))
    assert not any(r.ok for r in vd.check_pages(_pages_client(200, None)))
    assert not any(r.ok for r in vd.check_pages(_pages_client(307, "/somewhere")))


def test_bypass_header_only_when_configured(monkeypatch):
    monkeypatch.delenv("VERCEL_AUTOMATION_BYPASS_SECRET", raising=False)
    assert vd.BYPASS_HEADER not in vd.make_client("https://x.test").headers
    monkeypatch.setenv("VERCEL_AUTOMATION_BYPASS_SECRET", "s3cret")
    assert vd.make_client("https://x.test").headers[vd.BYPASS_HEADER] == "s3cret"


def test_main_requires_https():
    assert vd.main(["--url", "http://tevildo.test"]) == 1


# --- Through the API --------------------------------------------------------

def _seed(client) -> list[str]:
    """Two locked invoices in the window, one unlocked; settings with a category."""
    ids = []
    for n, locked in ((1, True), (2, True), (3, False)):
        resp = client.post("/api/invoices/upload",
                           files={"file": ("t.pdf", minimal_pdf(f"verify {n}"), "application/pdf")})
        inv_id = resp.json()["id"]
        client.put(f"/api/invoices/{inv_id}", json={
            "issue_date": (date.today() - timedelta(days=10 * n)).isoformat(), "invoice_type": "E",
            "invoice_number": f"00002-0000000{n}", "client_name": "Deel Inc", "currency": "USD",
            "total_original": 1175.00, "fx_rate": 1605.0, "total_ars": 1885875.00,
        })
        if locked:
            assert client.post(f"/api/invoices/{inv_id}/lock").status_code == 200
        ids.append(inv_id)
    client.put("/api/settings", json={"company_name": "Test SA", "current_category": "D", "income_type": "services"})
    return ids


@pytest.fixture
def seeded(client, db_session, category_version, monkeypatch):
    """Seeded app, expected values read from the same database, client signed out."""
    ids = _seed(client)
    client.cookies.clear()
    monkeypatch.setattr(vd, "check_pages", lambda c: [])  # no frontend in the test app
    return ids, vd.load_expected(db_session.connection(), date.today())


def test_matching_deployment_passes_every_check(seeded, client):
    _, exp = seeded

    results = vd.run_checks(client, exp, TEST_USERNAME, TEST_PASSWORD)

    assert [r for r in results if not r.ok] == []
    names = [r.name for r in results]
    assert "rolling 12-month usage: ARS 3,771,750.00 from 2 invoices" in names
    assert "accountant ZIP: 2 PDFs, none missing" in names
    assert "full backup: 3 PDFs, none missing" in names
    assert names[-1] == "after logout: GET /api/invoices"


def test_wrong_password_stops_after_login(seeded, client):
    _, exp = seeded
    results = vd.run_checks(client, exp, TEST_USERNAME, "wrong password!!")
    assert results[-1].name == "login" and not results[-1].ok


def test_changed_value_fails_and_skips_usage(seeded, client, db_session):
    ids, exp = seeded
    exp.invoices[ids[0]]["total_ars"] = Decimal("1.00")

    results = vd.run_checks(client, exp, TEST_USERNAME, TEST_PASSWORD)

    failed = {r.name: r.detail for r in results if not r.ok}
    assert "total_ars differ" in failed["invoices: 3 with identical fields"]
    assert "usage, categories, exports" in failed
    assert not any(r.name.startswith("rolling") for r in results)


def test_tampered_pdf_fails(seeded, client, db_session):
    ids, exp = seeded
    sf = db_session.get(StoredFile, db_session.get(Invoice, ids[1]).stored_file_id)
    (settings.tevildo_data_dir / sf.relative_path).write_bytes(b"%PDF-tampered")

    lenient = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)

    results = vd.run_checks(lenient, exp, TEST_USERNAME, TEST_PASSWORD)

    pdf = next(r for r in results if r.name.startswith("PDFs:"))
    assert not pdf.ok and "00002-00000002 (HTTP 500)" in pdf.detail
