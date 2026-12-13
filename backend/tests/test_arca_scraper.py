"""
ARCA scraper tests.

Offline tests parse a saved copy of the public categories page
(tests/fixtures/arca_categorias.html, fetched 2026-12-13). The live test
hits ARCA and only runs with `-m network`.
"""
from decimal import Decimal

import pytest
from bs4 import BeautifulSoup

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
    info = offline_scraper.parse_version_info()
    assert len(info["valid_from"]) == 10 and info["valid_from"][4] == "-"
    assert info["notes"]


def test_parse_requires_fetch():
    with pytest.raises(ValueError):
        ARCAScraper().parse_categories()


@pytest.mark.network
def test_scrape_live():
    result = ARCAScraper().scrape()
    _check_categories(result["categories"])
