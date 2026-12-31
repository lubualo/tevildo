"""
PDF parser tests over real sample invoices in data/sample/.

Samples are real invoices and stay out of git; these tests skip when absent.
ARCA file names encode the expected values: <CUIT>_<type code>_<PV>_<number>.pdf
"""
import re
from datetime import date

import pytest

from app.services.pdf_parser import InvoiceParser
from tests.conftest import SAMPLE_DIR

ARCA_NAME = re.compile(r"^(\d{11})_(\d{3})_(\d{5})_(\d{8})\.pdf$")
TYPE_CODES = {"001": "A", "006": "B", "011": "C", "019": "E"}
CREDIT_NOTE_CODES = {"003": "A", "008": "B", "013": "C", "021": "E"}  # the letter of the invoices they cancel

SAMPLES = sorted(SAMPLE_DIR.glob("*.pdf")) if SAMPLE_DIR.is_dir() else []
ARCA_SAMPLES = [p for p in SAMPLES if ARCA_NAME.match(p.name)]

pytestmark = pytest.mark.skipif(not SAMPLES, reason=f"no sample PDFs in {SAMPLE_DIR}")


@pytest.mark.parametrize("pdf_path", SAMPLES, ids=lambda p: p.name)
def test_parser_runs_on_every_sample(pdf_path):
    result = InvoiceParser(pdf_path).parse()
    assert "success" in result
    assert 0.0 <= result["confidence"] <= 1.0


@pytest.mark.parametrize("pdf_path", ARCA_SAMPLES, ids=lambda p: p.name)
def test_parser_extracts_arca_fields(pdf_path):
    _, type_code, pos, number = ARCA_NAME.match(pdf_path.name).groups()
    result = InvoiceParser(pdf_path).parse()

    assert result["success"] is True
    assert result["invoice_type"] == (TYPE_CODES | CREDIT_NOTE_CODES)[type_code]
    if type_code in CREDIT_NOTE_CODES:
        assert result["document_kind"] == "credit_note"
        assert re.fullmatch(r"\d{5}-\d{8}", result["cancels_number"])  # the invoice it cancels
    else:
        assert (result["document_kind"], result["cancels_number"]) == ("invoice", None)
    assert result["invoice_number"] == f"{pos}-{number}"
    date.fromisoformat(result["issue_date"])  # ISO-8601 YYYY-MM-DD
    assert result["cae"] and len(result["cae"]) == 14

    if result["invoice_type"] == "E":
        # Export invoices: foreign currency amount + FX rate, no ARS total on the PDF
        assert result["currency"] == "USD"
        assert result["total_original"] and result["total_original"] > 0
        assert result["fx_rate"] and result["fx_rate"] > 0
    else:
        # Domestic invoices: ARS total only (confidence stays below the
        # auto-PARSED threshold, so they land in NEEDS_REVIEW by design)
        assert result["currency"] == "ARS"
        assert result["total_ars"] and result["total_ars"] > 0
