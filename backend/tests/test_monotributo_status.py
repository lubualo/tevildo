"""
services/monotributo_status.py: the rules on top of the windows. Pure unit
tests (no database): table lookup by date, annualization, the exclusion check
against K (the only warning/danger), and own-category information.
"""
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.monotributo_status import (
    CategoryTable,
    Profile,
    build_status,
    exclusion_level,
    months_active,
    projected_category,
    status_to_json,
    table_at,
)

LETTERS = "ABCDEFGHIJK"
# The real ARCA tables in the local data (services limits, A..K)
FEB_2026 = [Decimal(v) for v in (
    "10277988.13", "15058447.71", "21113696.52", "26212853.42", "30833964.37", "38642048.36",
    "46211109.37", "70113407.33", "78479211.62", "89872640.30", "108357084.05",
)]
AUG_2026 = [Decimal(v) for v in (
    "12009410.45", "17595182.74", "24670494.31", "30628651.43", "36028231.33", "45151659.41",
    "53995798.87", "81924660.37", "91699761.90", "105012519.20", "126610838.75",
)]
# Versions as they were saved (start dates are fetch dates, see DATA_MODEL.md)
TABLES = [
    CategoryTable("2025-v1", date(2026, 2, 1), dict(zip(LETTERS, FEB_2026))),
    CategoryTable("2025-v2", date(2026, 6, 30), dict(zip(LETTERS, FEB_2026))),
    CategoryTable("2025-v3", date(2026, 8, 3), dict(zip(LETTERS, AUG_2026))),
    CategoryTable("2025-v4", date(2026, 10, 19), dict(zip(LETTERS, AUG_2026))),
    CategoryTable("2025-v5", date(2026, 11, 12), dict(zip(LETTERS, AUG_2026))),
]
# The local invoices (all locked), for the hand calculation
LOCAL_INVOICES = [
    ("2026-02-02", "00002-00000001", "7206060.00"),
    ("2026-04-01", "00002-00000002", "4466416.70"),
    ("2026-05-04", "00002-00000004", "3308549.14"),
    ("2026-05-29", "00002-00000005", "5055202.50"),
    ("2026-06-30", "00002-00000006", "5512098.53"),
    ("2026-07-31", "00002-00000007", "5610504.00"),
    ("2026-08-31", "00002-00000008", "3740310.00"),
    ("2026-10-01", "00002-00000009", "2237575.00"),
    ("2026-11-02", "00002-00000010", "2124590.00"),
    ("2026-11-30", "00002-00000011", "1885875.00"),
]
TODAY = date(2026, 12, 13)


def _inv(issue_date: str, total: str | None, number: str = "x", locked: bool = True):
    return SimpleNamespace(
        issue_date=issue_date, invoice_number=number, total_ars=Decimal(total) if total else None,
        locked_at=datetime(2026, 12, 1) if locked else None,
    )


def _local():
    return [_inv(d, t, n) for d, n, t in LOCAL_INVOICES]


def _profile(category: str | None = "D", start: date | None = date(2026, 2, 2)) -> Profile:
    return Profile("Test", category, "services", start)


def _flat_tables(k_limit: str = "1000.00", valid_from: date = date(2025, 1, 1)) -> list[CategoryTable]:
    """One table whose limits grow by 100 from A (100) to K (k_limit)."""
    limits = {letter: Decimal(100 * (i + 1)) for i, letter in enumerate(LETTERS)}
    limits["K"] = Decimal(k_limit)
    return [CategoryTable("flat", valid_from, limits)]


# --- Table lookup -----------------------------------------------------------

@pytest.mark.parametrize("on, name", [
    (date(2026, 2, 1), "2025-v1"),
    (date(2026, 6, 29), "2025-v1"),
    (date(2026, 6, 30), "2025-v2"),
    (date(2026, 8, 1), "2025-v2"),  # the Aug table started 08-01 but was saved as 08-03 (known, documented)
    (date(2026, 8, 3), "2025-v3"),
    (date(2026, 12, 13), "2025-v5"),
])
def test_table_at_picks_the_latest_start_on_or_before(on, name):
    assert table_at(TABLES, on).name == name


def test_same_start_picks_the_version_saved_last():
    # load_tables returns versions in creation order within the same start date
    first, second = CategoryTable("old", date(2026, 2, 1), {}), CategoryTable("new", date(2026, 2, 1), {})
    assert table_at([first, second], date(2026, 3, 1)).name == "new"


def test_no_table_before_the_first_one():
    assert table_at(TABLES, date(2026, 1, 31)) is None


# --- Pure helpers -----------------------------------------------------------

@pytest.mark.parametrize("start, end, months", [
    (date(2026, 2, 2), date(2026, 12, 31), 11),
    (date(2026, 2, 2), date(2026, 6, 30), 5),
    (date(2026, 1, 31), date(2026, 6, 30), 6),
    (date(2025, 1, 1), date(2026, 12, 31), 24),
    (date(2027, 1, 1), date(2026, 12, 31), 0),
])
def test_months_active_counts_both_ends(start, end, months):
    assert months_active(start, end) == months


def test_projected_category_limit_is_inclusive():
    table = _flat_tables()[0]
    assert projected_category(Decimal("100.00"), table) == "A"
    assert projected_category(Decimal("100.01"), table) == "B"
    assert projected_category(Decimal("5000"), table) == "K"


@pytest.mark.parametrize("percentage, level", [
    (Decimal("69.99"), "safe"), (Decimal("70.00"), "warning"), (Decimal("89.99"), "warning"),
    (Decimal("90.00"), "danger"), (Decimal("120"), "danger"),
])
def test_exclusion_level_thresholds(percentage, level):
    assert exclusion_level(percentage) == level


# --- Hand calculation on the local data -------------------------------------

def test_local_data_matches_the_hand_calculation():
    status = build_status(TODAY, _profile(), _local(), TABLES)

    exclusion = status.totals["exclusion"]
    assert (exclusion.window.date_from, exclusion.window.date_to) == (date(2025, 12, 1), TODAY)
    assert exclusion.locked_total == Decimal("41147180.87") and len(exclusion.locked) == 10
    assert status.exclusion.percentage == Decimal("32.50") and status.exclusion.status == "safe"

    current = status.current_recategorization
    assert current.totals.locked_total == Decimal("41147180.87")
    assert (current.months_active, current.annualized) == (11, True)
    assert current.computed_total.quantize(Decimal("0.01")) == Decimal("44887833.68")
    assert current.projected_category == "F"
    # Exact margin is 241840.259...: rounded down, never overstated
    assert current.headroom_next == Decimal("241840.25")  # raw ARS before the projection moves to G
    assert current.headroom_current < 0  # over D: information, not an alert

    last = status.last_recategorization
    assert last.totals.locked_total == Decimal("25548326.87")  # includes the 2026-06-30 invoice
    assert not last.applies and last.months_active == 5


# --- Annualization ----------------------------------------------------------

def test_without_activity_start_nothing_is_annualized():
    status = build_status(TODAY, _profile(start=None), _local(), TABLES)
    current = status.current_recategorization
    assert current.applies and not current.annualized and current.months_active is None
    assert current.computed_total == Decimal("41147180.87") and current.projected_category == "F"


def test_twelve_months_or_more_is_not_annualized():
    status = build_status(TODAY, _profile(start=date(2025, 1, 1)), _local(), TABLES)
    assert not status.current_recategorization.annualized


@pytest.mark.parametrize("start, applies", [
    (date(2026, 1, 1), True),  # the whole Jan–Jun semester: annualized over 6 months
    (date(2026, 1, 15), False),  # 6 calendar months counted, but not a full semester
])
def test_recategorization_needs_a_full_calendar_semester(start, applies):
    status = build_status(date(2026, 7, 10), _profile(start=start), [_inv("2026-03-01", "300.00")], _flat_tables())
    last = status.last_recategorization
    assert last.applies is applies
    if applies:
        assert (last.months_active, last.computed_total) == (6, Decimal("600.00"))
    else:
        assert last.reason.startswith("No aplica: menos de un semestre")


def test_activity_after_the_window_does_not_apply():
    status = build_status(date(2026, 7, 10), _profile(start=date(2026, 7, 1)), [], TABLES)
    assert not status.last_recategorization.applies
    assert status.last_recategorization.reason.startswith("Sin actividad")


def test_annualized_over_k_stays_in_k():
    # 6 months of activity at 600 -> 1200 a year, over K (1000): K, not excluded
    invoices = [_inv("2026-07-15", "600.00")]
    status = build_status(date(2027, 1, 10), _profile(start=date(2026, 7, 1)), invoices, _flat_tables())
    last = status.last_recategorization  # Jul–Dec 2026, deadline 2027-02-05 not reached: today's table
    assert last.applies and last.annualized and last.months_active == 6
    assert last.computed_total == Decimal("1200.00")
    assert last.projected_category == "K" and last.exceeds_max and last.headroom_next is None
    assert status.exclusion.status == "safe"  # real income (600) is 60 % of K


# --- Exclusion vs own category ----------------------------------------------

def test_over_own_category_is_never_an_alert():
    invoices = [_inv("2026-11-30", "500.00")]  # way over A (100), 50 % of K
    status = build_status(TODAY, _profile(category="A", start=None), invoices, _flat_tables())
    assert status.current_recategorization.headroom_current == Decimal("-400.00")
    assert status.current_recategorization.projected_category == "E"
    assert status.exclusion.status == "safe"


@pytest.mark.parametrize("total, level", [("699.90", "safe"), ("700.00", "warning"), ("900.00", "danger")])
def test_exclusion_status_follows_the_rolling_total_against_k(total, level):
    status = build_status(TODAY, _profile(start=None), [_inv("2026-11-30", total)], _flat_tables())
    assert status.exclusion.status == level


def test_pending_never_raises_the_exclusion_status():
    invoices = [_inv("2026-11-30", "100.00"), _inv("2026-12-01", "850.00", locked=False)]
    status = build_status(TODAY, _profile(start=None), invoices, _flat_tables())
    assert status.exclusion.percentage == Decimal("10.00")
    assert status.exclusion.with_pending_percentage == Decimal("95.00")
    assert status.exclusion.status == "safe"
    assert status.totals["exclusion"].locked_total == Decimal("100.00")


def test_history_is_judged_against_k_at_each_issue_date():
    # 1100 in Feb 2026 was over the K of its own table (1000), though today's K is 2000
    tables = _flat_tables("1000.00", date(2025, 1, 1)) + [
        CategoryTable("later", date(2026, 8, 1), {**_flat_tables()[0].limits, "K": Decimal("2000.00")})
    ]
    status = build_status(TODAY, _profile(start=None), [_inv("2026-02-10", "1100.00", "00002-00000001")], tables)
    peak = status.exclusion.peak
    assert (peak.issue_date, peak.limit_k, peak.breached) == ("2026-02-10", Decimal("1000.00"), True)
    assert status.exclusion.percentage == Decimal("55.00")  # today, against today's K
    assert status.exclusion.status == "danger"  # the breach is inside today's window


def test_a_breach_older_than_the_window_stays_in_the_history_only():
    tables = _flat_tables("1000.00", date(2024, 1, 1))
    status = build_status(TODAY, _profile(start=None), [_inv("2024-03-10", "1100.00", "00002-00000001")], tables)
    assert status.exclusion.peak.breached  # still shown, in red, as the historical peak
    assert (status.exclusion.percentage, status.exclusion.status) == (Decimal("0.00"), "safe")


def test_invoices_before_any_table_are_listed_as_unjudged():
    tables = _flat_tables(valid_from=date(2026, 6, 1))
    status = build_status(TODAY, _profile(start=None), [_inv("2026-02-10", "10.00", "00002-00000001")], tables)
    assert status.exclusion.unjudged == ("00002-00000001",)
    assert status.exclusion.peak is None


def test_without_a_table_there_is_no_exclusion_check():
    status = build_status(TODAY, _profile(), _local(), [])
    assert status.table is None and status.exclusion is None and status.categories == ()
    assert status.current_recategorization.projected_category is None
    assert status_to_json(status)["exclusion"] is None


# --- JSON -------------------------------------------------------------------

def test_json_sends_money_as_exact_strings():
    body = status_to_json(build_status(TODAY, _profile(), _local(), TABLES))
    assert body["windows"]["exclusion"]["locked_total_ars"] == "41147180.87"
    assert body["recategorizations"]["current"]["computed_total_ars"] == "44887833.68"
    assert body["recategorizations"]["current"]["headroom_next_ars"] == "241840.25"
    assert body["exclusion"]["limit_k_ars"] == "126610838.75"
    assert [c["category_letter"] for c in body["categories"] if c["is_projected"]] == ["F"]
    assert body["windows"]["current_recategorization"]["period"] == "ene–dic 2026"
