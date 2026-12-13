"""
Monotributo usage window.

The rolling 12-month total (dashboard, Excel and ZIP exports, the data copy
check) is the sum of locked invoices issued inside this window. Keeping the
window in one place means every report agrees on which invoices count.
"""
from datetime import date, timedelta

ROLLING_WINDOW_DAYS = 365


def rolling_window(today: date) -> tuple[date, date]:
    """(date_from, date_to) of the rolling 12-month window, both inclusive."""
    return today - timedelta(days=ROLLING_WINDOW_DAYS), today
