"""
Monotributo windows: which invoices count, and when.

The Annex of Ley 24.977 uses two different windows:
- Exclusión (art. 20 a): rolling. The income of the 12 months before each new
  income, including it, must stay under the category K limit.
- Recategorización (art. 9): every semester. The 12 closed calendar months
  ending June 30 (recategorized by August 5) or December 31 (by February 5)
  set the category.

Every consumer (dashboard, Excel, accountant ZIP, copy_data,
verify_deployment) gets its windows from monotributo_windows(), so they can't
disagree about which invoices count. Windows are derived views: they read
invoice snapshots and never change them.

The edges of the rolling window aren't settled anywhere official: the law
says "últimos doce (12) meses", ARCA's FAQ "sumándolo a lo que haya recibido
en los 12 meses anteriores", analysts read it as the current month plus the 11
before it. This module takes the most pessimistic reading (decided by the user
2026-12-14): the 12 full calendar months before the month of the income, plus
that month up to the income. It contains every other reading (date to date,
current month plus 11), so it never shows less income than ARCA could count.

Credit notes (notas de crédito, full cancellations): art. 3 leaves out the
sales "que hubieran sido dejadas sin efecto", but nothing official says in
which period a cancelled sale stops counting: never (it drops out), or from
the credit note's date on. Again the most pessimistic reading (user,
2026-12-31, not confirmed by the accountant): an invoice doesn't count in a
window that also contains its locked credit note, and a credit note never
counts by itself. So a window that holds the invoice but not yet its credit
note still counts the invoice, and a credit note whose invoice fell out of the
window subtracts nothing. cancelled_in() is the only place that decides it.
"""
import calendar
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import Select, select

from app.models.invoice import CREDIT_NOTE, Invoice

ARGENTINA_TZ = ZoneInfo("America/Argentina/Buenos_Aires")
MONTHS_PER_YEAR = 12
MONTHS_PER_SEMESTER = 6
SPANISH_MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")

EXCLUSION = "exclusion"
CURRENT_RECATEGORIZATION = "current_recategorization"
LAST_RECATEGORIZATION = "last_recategorization"


def argentina_today(now: datetime | None = None) -> date:
    """Today's date in Argentina (the server clock is UTC on Vercel)."""
    return (now or datetime.now(timezone.utc)).astimezone(ARGENTINA_TZ).date()


def add_months(day: date, months: int) -> date:
    """Same day `months` later (or earlier), clamped to the end of a shorter month."""
    index = day.year * MONTHS_PER_YEAR + day.month - 1 + months
    year, month = index // MONTHS_PER_YEAR, index % MONTHS_PER_YEAR + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def month_label(day: date) -> str:
    return f"{SPANISH_MONTHS[day.month - 1]} {day.year}"


class InvoiceAmounts(Protocol):
    """What a window needs from an invoice or a credit note: ORM objects and Core rows both fit."""
    id: str
    issue_date: str | None
    locked_at: datetime | None
    total_ars: Decimal | None
    document_kind: str
    cancels_invoice_id: str | None


@dataclass(frozen=True)
class Window:
    key: str
    title: str
    date_from: date
    date_to: date  # inclusive

    def contains(self, issue_date: str | None) -> bool:
        # Business dates are ISO strings, so string order is date order
        return issue_date is not None and self.date_from.isoformat() <= issue_date <= self.date_to.isoformat()

    @property
    def period(self) -> str:
        """'ene–dic 2026', 'jul 2025–jun 2026', or '01/12/2025–13/12/2026' for the rolling window."""
        if self.key == EXCLUSION:
            return f"{self.date_from:%d/%m/%Y}–{self.date_to:%d/%m/%Y}"
        if self.date_from.year == self.date_to.year:
            return f"{SPANISH_MONTHS[self.date_from.month - 1]}–{month_label(self.date_to)}"
        return f"{month_label(self.date_from)}–{month_label(self.date_to)}"

    @property
    def label(self) -> str:
        return f"{self.title} ({self.period})"


def exclusion_window(on: date) -> Window:
    """Art. 20 a), most pessimistic reading: the 12 calendar months before `on`'s month, plus that month up to `on`."""
    start = add_months(on.replace(day=1), -MONTHS_PER_YEAR)
    return Window(EXCLUSION, "Exclusión: últimos 12 meses", start, on)


def semester_end(day: date) -> date:
    """June 30 or December 31 of the semester `day` falls in."""
    return date(day.year, 6, 30) if day.month <= MONTHS_PER_SEMESTER else date(day.year, 12, 31)


def recategorization_window(key: str, title: str, end: date) -> Window:
    """The 12 calendar months ending on the semester close `end` (art. 9)."""
    start = add_months(end, -(MONTHS_PER_YEAR - 1)).replace(day=1)
    return Window(key, title, start, end)


def recategorization_deadline(end: date) -> date:
    """Last day to recategorize for the semester closing on `end`: August 5 or February 5."""
    return date(end.year, 8, 5) if end.month == 6 else date(end.year + 1, 2, 5)


@dataclass(frozen=True)
class Windows:
    exclusion: Window
    current_recategorization: Window  # closes at the end of this semester
    last_recategorization: Window  # the most recent closed semester

    def all(self) -> tuple[Window, ...]:
        return (self.exclusion, self.current_recategorization, self.last_recategorization)

    @property
    def span(self) -> tuple[date, date]:
        """The windows overlap, so their union is one contiguous range."""
        return (min(w.date_from for w in self.all()), max(w.date_to for w in self.all()))

    def contains(self, issue_date: str | None) -> bool:
        return any(w.contains(issue_date) for w in self.all())


def monotributo_windows(today: date) -> Windows:
    """The single entry point: every report asks for its windows here."""
    current_end = semester_end(today)
    last_end = semester_end(add_months(current_end, -MONTHS_PER_SEMESTER))
    return Windows(
        exclusion=exclusion_window(today),
        current_recategorization=recategorization_window(
            CURRENT_RECATEGORIZATION, "Recategorización en curso", current_end
        ),
        last_recategorization=recategorization_window(LAST_RECATEGORIZATION, "Última recategorización", last_end),
    )


def invoices_between(date_from: date, date_to: date) -> Select:
    """Core select of every invoice issued in [date_from, date_to]; runs on a Session or a Connection."""
    return (
        select(Invoice.__table__)
        .where(Invoice.issue_date >= date_from.isoformat(), Invoice.issue_date <= date_to.isoformat())
        .order_by(Invoice.issue_date, Invoice.invoice_number)
    )


@dataclass(frozen=True)
class WindowTotals:
    """Audited (locked) total of a window, with unlocked invoices kept apart as pending."""
    window: Window
    locked: tuple[InvoiceAmounts, ...]
    locked_total: Decimal
    pending: tuple[InvoiceAmounts, ...]
    pending_total: Decimal  # of the pending invoices that have an ARS amount
    pending_without_amount: int  # unlocked, or locked before the lock rule required an amount
    cancelled: tuple[InvoiceAmounts, ...]  # invoices left out: their locked credit note is in the window too


def is_audited(inv: InvoiceAmounts) -> bool:
    """Counts in the audited totals: locked, with an ARS amount."""
    return inv.locked_at is not None and inv.total_ars is not None


def is_credit_note(inv: InvoiceAmounts) -> bool:
    return inv.document_kind == CREDIT_NOTE


def cancelled_in(period: Iterable[InvoiceAmounts]) -> frozenset[str]:
    """
    Ids of the invoices that don't count in a period, given everything issued in it.

    The credit-note rule (module docstring): an invoice is cancelled in a
    period only when its locked credit note is in that period too. An unlocked
    credit note cancels nothing yet.
    """
    return frozenset(
        doc.cancels_invoice_id
        for doc in period
        if is_credit_note(doc) and doc.locked_at is not None and doc.cancels_invoice_id is not None
    )


def window_totals(window: Window, invoices: Iterable[InvoiceAmounts]) -> WindowTotals:
    inside = [inv for inv in invoices if window.contains(inv.issue_date)]
    cancelled_ids = cancelled_in(inside)
    sales = [inv for inv in inside if not is_credit_note(inv)]  # a credit note never counts by itself
    counted = [inv for inv in sales if inv.id not in cancelled_ids]
    # The lock rule (services/invoice_rules.py) requires total_ars, so a locked
    # row without it can only predate the rule. It can't be audited: it is
    # reported with the invoices that have no amount, never added as zero.
    locked = tuple(inv for inv in counted if is_audited(inv))
    pending = tuple(inv for inv in counted if not is_audited(inv))
    return WindowTotals(
        window=window,
        locked=locked,
        locked_total=sum((inv.total_ars for inv in locked), Decimal(0)),
        pending=pending,
        pending_total=sum((inv.total_ars for inv in pending if inv.total_ars is not None), Decimal(0)),
        pending_without_amount=sum(1 for inv in pending if inv.total_ars is None),
        cancelled=tuple(inv for inv in sales if inv.id in cancelled_ids),
    )
