"""
services/windows.py: window edges (boundary days, semester rollovers, leap
years), Argentina's date, Decimal totals with pending invoices kept apart, and
the credit-note rule. Pure unit tests: no database.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import count
from types import SimpleNamespace

import pytest

from app.models.invoice import CREDIT_NOTE, INVOICE
from app.services.windows import (
    add_months,
    argentina_today,
    cancelled_in,
    exclusion_window,
    monotributo_windows,
    recategorization_deadline,
    window_totals,
)

LOCKED_AT = datetime(2026, 12, 1)


_IDS = count(1)


def _inv(issue_date: str | None, total: str | None, locked: bool = True):
    return SimpleNamespace(
        id=f"inv-{next(_IDS)}", issue_date=issue_date, total_ars=Decimal(total) if total is not None else None,
        locked_at=LOCKED_AT if locked else None, invoice_number=None,
        document_kind=INVOICE, cancels_invoice_id=None,
    )


def _credit_note(cancels, issue_date: str, locked: bool = True):
    """A credit note for the whole of `cancels`, dated `issue_date`."""
    return SimpleNamespace(
        id=f"nc-{next(_IDS)}", issue_date=issue_date, total_ars=cancels.total_ars,
        locked_at=LOCKED_AT if locked else None, invoice_number=None,
        document_kind=CREDIT_NOTE, cancels_invoice_id=cancels.id,
    )


# --- Dates ------------------------------------------------------------------

@pytest.mark.parametrize("day, months, expected", [
    (date(2026, 12, 13), -12, date(2025, 12, 13)),
    (date(2026, 3, 31), -1, date(2026, 2, 28)),  # clamped to the shorter month
    (date(2028, 2, 29), -12, date(2027, 2, 28)),  # leap day, no Feb 29 a year earlier
    (date(2026, 1, 31), 1, date(2026, 2, 28)),
    (date(2026, 12, 31), -11, date(2026, 1, 31)),
])
def test_add_months(day, months, expected):
    assert add_months(day, months) == expected


def test_argentina_today_is_a_day_behind_utc_late_at_night():
    # 23:30 in Buenos Aires (UTC-3) is already 02:30 of the next day in UTC
    utc = datetime(2027, 1, 1, 2, 30, tzinfo=timezone.utc)
    assert argentina_today(utc) == date(2026, 12, 31)
    assert argentina_today(datetime(2027, 1, 1, 3, 0, tzinfo=timezone.utc)) == date(2027, 1, 1)


# --- Exclusion window (rolling: 12 full months + the month in progress) ------

@pytest.mark.parametrize("on, start", [
    (date(2026, 12, 13), date(2025, 12, 1)),
    (date(2026, 12, 1), date(2025, 12, 1)),  # first day of a month: 12 full months plus that day
    (date(2026, 3, 31), date(2025, 3, 1)),  # the 31st: 13 full calendar months
    (date(2026, 4, 30), date(2025, 4, 1)),
    (date(2028, 2, 29), date(2027, 2, 1)),  # leap day
    (date(2029, 2, 28), date(2028, 2, 1)),  # the window includes the leap day
    (date(2027, 1, 1), date(2026, 1, 1)),  # Dec 31 → Jan 1: the start moves a whole month
    (date(2026, 12, 31), date(2025, 12, 1)),
])
def test_exclusion_window_edges(on, start):
    window = exclusion_window(on)
    assert (window.date_from, window.date_to) == (start, on)


def test_exclusion_window_contains_every_other_reading():
    """Pessimistic: never less than date to date or the current month plus the 11 before it."""
    day = date(2025, 1, 1)
    while day <= date(2029, 12, 31):
        start = exclusion_window(day).date_from
        assert start <= add_months(day, -12) + timedelta(days=1)  # date to date
        assert start <= add_months(day.replace(day=1), -11)  # current month plus 11
        day += timedelta(days=1)


def test_exclusion_window_boundary_days():
    window = exclusion_window(date(2026, 12, 13))
    assert window.contains("2025-12-01")  # first day
    assert window.contains("2026-12-13")  # the day of the new income, included
    assert not window.contains("2025-11-30")  # the day before
    assert not window.contains("2026-12-14")  # after today
    assert not window.contains(None)


# --- Recategorization windows (closed semesters) -----------------------------

def _recats(today: date) -> tuple[tuple[date, date], tuple[date, date]]:
    w = monotributo_windows(today)
    current, last = w.current_recategorization, w.last_recategorization
    return (current.date_from, current.date_to), (last.date_from, last.date_to)


def test_windows_mid_second_semester():
    current, last = _recats(date(2026, 12, 13))
    assert current == (date(2026, 1, 1), date(2026, 12, 31))
    assert last == (date(2025, 7, 1), date(2026, 6, 30))


def test_december_31_to_january_1_rollover():
    assert _recats(date(2026, 12, 31)) == (
        (date(2026, 1, 1), date(2026, 12, 31)), (date(2025, 7, 1), date(2026, 6, 30))
    )
    # Jan 1: Jan–Dec closes and becomes the recategorization due by Feb 5
    assert _recats(date(2027, 1, 1)) == (
        (date(2026, 7, 1), date(2027, 6, 30)), (date(2026, 1, 1), date(2026, 12, 31))
    )


def test_june_30_to_july_1_rollover():
    assert _recats(date(2026, 6, 30)) == (
        (date(2025, 7, 1), date(2026, 6, 30)), (date(2025, 1, 1), date(2025, 12, 31))
    )
    assert _recats(date(2026, 7, 1)) == (
        (date(2026, 1, 1), date(2026, 12, 31)), (date(2025, 7, 1), date(2026, 6, 30))
    )


def test_recategorization_boundary_days():
    w = monotributo_windows(date(2026, 12, 13))
    assert w.last_recategorization.contains("2026-06-30")
    assert not w.last_recategorization.contains("2026-07-01")
    assert w.current_recategorization.contains("2026-01-01")
    assert not w.current_recategorization.contains("2025-12-31")


def test_leap_year_february_is_inside_its_semester():
    w = monotributo_windows(date(2028, 3, 1))
    assert w.last_recategorization.contains("2028-02-29") is False  # Jan–Dec 2027 is the closed one
    assert w.current_recategorization.contains("2028-02-29")


def test_deadlines():
    assert recategorization_deadline(date(2026, 6, 30)) == date(2026, 8, 5)
    assert recategorization_deadline(date(2026, 12, 31)) == date(2027, 2, 5)


def test_labels_and_span():
    w = monotributo_windows(date(2026, 12, 13))
    assert w.exclusion.label == "Exclusión: últimos 12 meses (01/12/2025–13/12/2026)"
    assert w.current_recategorization.label == "Recategorización en curso (ene–dic 2026)"
    assert w.last_recategorization.label == "Última recategorización (jul 2025–jun 2026)"
    assert w.span == (date(2025, 7, 1), date(2026, 12, 31))


# --- Totals -----------------------------------------------------------------

def test_totals_are_exact_decimals():
    window = exclusion_window(date(2026, 12, 13))
    totals = window_totals(window, [_inv("2026-11-30", "0.10"), _inv("2026-11-29", "0.20")])
    assert totals.locked_total == Decimal("0.30")  # 0.1 + 0.2 as floats is 0.30000000000000004
    assert isinstance(totals.locked_total, Decimal)


def test_pending_is_kept_out_of_the_audited_total():
    window = exclusion_window(date(2026, 12, 13))
    totals = window_totals(window, [
        _inv("2026-11-30", "1000.00"),
        _inv("2026-12-01", "500.00", locked=False),
        _inv("2026-12-02", None, locked=False),
        _inv("2025-11-30", "999.00"),  # outside: the day before the window
        _inv(None, None, locked=False),  # no issue date: in no window
    ])
    assert totals.locked_total == Decimal("1000.00") and len(totals.locked) == 1
    assert totals.pending_total == Decimal("500.00") and len(totals.pending) == 2
    assert totals.pending_without_amount == 1


def test_a_locked_invoice_without_amount_is_never_added():
    # Only possible for data older than the lock rule; reported, not summed as zero
    totals = window_totals(exclusion_window(date(2026, 12, 13)), [_inv("2026-11-30", "10.00"), _inv("2026-11-29", None)])
    assert (totals.locked_total, len(totals.locked), totals.pending_without_amount) == (Decimal("10.00"), 1, 1)


def test_empty_window_totals_are_decimal_zero():
    totals = window_totals(exclusion_window(date(2026, 12, 13)), [])
    assert totals.locked_total == Decimal(0) and totals.pending_total == Decimal(0)


# --- Credit notes -----------------------------------------------------------
# The rule: an invoice doesn't count in a window that also contains its locked
# credit note; a credit note never counts by itself.

DEC_13 = exclusion_window(date(2026, 12, 13))  # 2025-12-01 to 2026-12-13


def test_an_invoice_and_its_credit_note_in_the_same_window_cancel_out():
    sale, other = _inv("2026-11-02", "1000.00"), _inv("2026-11-10", "250.00")
    totals = window_totals(DEC_13, [sale, other, _credit_note(sale, "2026-11-20")])
    assert totals.locked == (other,) and totals.locked_total == Decimal("250.00")
    assert totals.cancelled == (sale,)
    assert totals.pending == () and totals.pending_total == Decimal(0)


def test_a_credit_note_dated_after_the_window_leaves_the_invoice_counted():
    # Recategorization to June 30: the invoice is in, its July credit note isn't yet
    windows = monotributo_windows(date(2026, 8, 1))
    sale = _inv("2026-06-20", "1000.00")
    documents = [sale, _credit_note(sale, "2026-07-05")]
    closed = window_totals(windows.last_recategorization, documents)
    assert closed.locked_total == Decimal("1000.00") and closed.cancelled == ()
    # The rolling window of August 1 holds both: there the sale is cancelled
    rolling = window_totals(windows.exclusion, documents)
    assert rolling.locked_total == Decimal(0) and rolling.cancelled == (sale,)


def test_a_credit_note_whose_invoice_fell_out_of_the_window_subtracts_nothing():
    old_sale = _inv("2025-11-20", "1000.00")  # before the window starts (2025-12-01)
    kept = _inv("2026-01-10", "500.00")
    totals = window_totals(DEC_13, [old_sale, kept, _credit_note(old_sale, "2025-12-05")])
    assert totals.locked_total == Decimal("500.00")  # not 500 - 1000
    assert totals.locked == (kept,) and totals.cancelled == ()


def test_an_unlocked_credit_note_cancels_nothing_and_is_not_pending_income():
    sale = _inv("2026-11-02", "1000.00")
    totals = window_totals(DEC_13, [sale, _credit_note(sale, "2026-11-20", locked=False)])
    assert totals.locked_total == Decimal("1000.00") and totals.cancelled == ()
    assert totals.pending == () and totals.pending_total == Decimal(0)


def test_a_cancelled_invoice_that_is_still_unlocked_is_not_pending():
    sale = _inv("2026-11-02", "1000.00", locked=False)
    totals = window_totals(DEC_13, [sale, _credit_note(sale, "2026-11-20")])
    assert totals.pending == () and totals.pending_total == Decimal(0)
    assert totals.cancelled == (sale,)


def test_a_credit_note_alone_never_counts():
    elsewhere = _inv("2024-01-01", "1000.00")  # not among the documents given
    totals = window_totals(DEC_13, [_credit_note(elsewhere, "2026-11-20")])
    assert totals.locked == () and totals.locked_total == Decimal(0)
    assert totals.cancelled == () and totals.pending == ()


def test_cancelled_in_reads_only_locked_credit_notes_of_the_period():
    sale, other = _inv("2026-11-02", "1000.00"), _inv("2026-11-03", "10.00")
    assert cancelled_in([sale, other, _credit_note(sale, "2026-11-20")]) == {sale.id}
    assert cancelled_in([sale, _credit_note(sale, "2026-11-20", locked=False)]) == frozenset()
    assert cancelled_in([sale, other]) == frozenset()
