"""
ARCA scraper tests.

Offline tests parse a saved copy of the public categories page
(tests/fixtures/arca_categorias.html, fetched 2026-12-13); the update endpoint
is tested with a stubbed scrape. The live test hits ARCA and only runs with
`-m network`.
"""
from decimal import Decimal

import pytest
from bs4 import BeautifulSoup

from app.models import MonotributoCategoryVersion
from app.services.arca_scraper import ARCAScraper
from tests.conftest import FIXTURES_DIR

LETTERS = list("ABCDEFGHIJK")


def _check_categories(categories):
    assert [c["category_letter"] for c in categories] == LETTERS
    limits = [c["annual_income_limit_services"] for c in categories]
    assert all(isinstance(v, Decimal) and v > 0 for v in limits)
    assert limits == sorted(limits), "limits must increase from A to K"
    for c in categories:
        assert c["total_monthly_services"] > 0


@pytest.fixture
def offline_scraper():
    scraper = ARCAScraper()
    scraper.html_content = (FIXTURES_DIR / "arca_categorias.html").read_bytes()
    scraper.soup = BeautifulSoup(scraper.html_content, "html.parser")
    return scraper


def test_parse_categories_offline(offline_scraper):
    _check_categories(offline_scraper.parse_categories())


def test_parse_version_info_offline(offline_scraper):
    # The page says "Valores de aplicación desde el 1/08/2026"
    info = offline_scraper.parse_version_info()
    assert info["valid_from"] == "2026-08-01"
    assert info["notes"] == "Valores de aplicación desde 1/08/2026 - ARCA"


def test_parse_version_info_without_a_date_falls_back_to_the_fetch_date():
    scraper = ARCAScraper()
    scraper.soup = BeautifulSoup("<p>Sin fecha</p>", "html.parser")
    info = scraper.parse_version_info()
    assert info["notes"].startswith("ARCA category limits - fetched")


# --- POST /api/monotributo/categories/update (versions are immutable) -------

def _scraped(valid_from: str, k_limit: str = "126610838.75") -> dict:
    categories = []
    for i, letter in enumerate(LETTERS, start=1):
        limit = Decimal(k_limit) if letter == "K" else Decimal(i * 1_000_000)
        categories.append({
            "category_letter": letter, "annual_income_limit_services": limit, "annual_income_limit_goods": limit,
            "total_monthly_services": Decimal(i * 1000), "total_monthly_goods": Decimal(i * 1000),
        })
    return {"version_info": {"valid_from": valid_from, "notes": "test"}, "categories": categories}


@pytest.fixture
def scrape(monkeypatch):
    """Make the update endpoint 'scrape' the given data."""
    def use(data: dict):
        monkeypatch.setattr(ARCAScraper, "scrape", lambda self: data)
    return use


def _versions(db_session):
    return [
        (v.name, v.valid_from, v.valid_to)
        for v in db_session.query(MonotributoCategoryVersion).order_by(MonotributoCategoryVersion.valid_from)
    ]


def test_same_limits_with_another_date_is_not_a_new_version(client, db_session, scrape):
    scrape(_scraped("2026-08-01"))
    assert client.post("/api/monotributo/categories/update").json()["status"] == "created"
    scrape(_scraped("2026-08-03"))
    assert client.post("/api/monotributo/categories/update").json()["status"] == "up_to_date"
    assert _versions(db_session) == [("2025-v1", "2026-08-01", None)]


def test_new_limits_close_the_previous_version_where_the_new_one_starts(client, db_session, scrape):
    scrape(_scraped("2026-08-01"))
    client.post("/api/monotributo/categories/update")
    scrape(_scraped("2027-02-01", k_limit="140000000.00"))
    body = client.post("/api/monotributo/categories/update").json()
    assert body["status"] == "updated" and body["valid_from"] == "2027-02-01"
    assert _versions(db_session) == [("2025-v1", "2026-08-01", "2027-02-01"), ("2025-v2", "2027-02-01", None)]


def test_new_limits_starting_before_the_current_version_are_refused(client, db_session, scrape):
    scrape(_scraped("2026-08-01"))
    client.post("/api/monotributo/categories/update")
    scrape(_scraped("2026-07-01", k_limit="140000000.00"))
    resp = client.post("/api/monotributo/categories/update")
    assert resp.status_code == 409 and "No se guardó nada" in resp.json()["detail"]
    assert _versions(db_session) == [("2025-v1", "2026-08-01", None)]


def test_an_incomplete_arca_table_is_refused(client, db_session, scrape):
    data = _scraped("2026-08-01")
    data["categories"] = data["categories"][:-1]  # no K
    scrape(data)
    resp = client.post("/api/monotributo/categories/update")
    assert resp.status_code == 502 and "No se guardó nada" in resp.json()["detail"]
    assert _versions(db_session) == []


def test_usage_names_the_start_of_a_table_not_yet_in_force(client, scrape):
    scrape(_scraped("2099-02-01"))
    client.post("/api/monotributo/categories/update")
    resp = client.get("/api/monotributo/usage")
    assert resp.status_code == 404 and "empieza el 2099-02-01" in resp.json()["detail"]


def test_parse_requires_fetch():
    with pytest.raises(ValueError):
        ARCAScraper().parse_categories()


@pytest.mark.network
def test_scrape_live():
    result = ARCAScraper().scrape()
    _check_categories(result["categories"])
