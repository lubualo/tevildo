"""
Monotributo status: the windows of services/windows.py judged against the
category tables, following the Annex of Ley 24.977.

- Exclusión (art. 20 a): the rolling locked total against the category K
  limit of the table in force that day. This is the only figure that can
  raise a warning or danger: going over K excludes you from the regime from
  that very day (art. 21). Every locked invoice is also judged against K of
  the table in force at its own issue date (the history peak); a breach
  inside today's window is danger, an older one stays in the peak.
- Recategorización (art. 9): the semester windows give a projected category
  and headroom. Going over your own category's limit mid-semester is not a
  violation, only information for the next recategorization, so it never
  raises a warning.
- Less than 12 months of activity (art. 12, ARCA FAQ 139425): once a full
  calendar semester has passed (activity since its January 1 / July 1), the
  income is annualized (÷ months × 12, the start month counted whole).

Everything is Decimal; pending (unlocked) invoices are reported next to the
audited totals, never added to them. build_status() is pure; load_status()
reads what it needs from a Session or a Connection, so the API, the exports,
copy_data and verify_deployment all compute the same thing.
"""
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Literal, Protocol

from sqlalchemy import select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from app.models.invoice import Invoice
from app.models.monotributo import MonotributoCategoryLimit, MonotributoCategoryVersion
from app.models.settings import UserSettings
from app.services.windows import (
    MONTHS_PER_SEMESTER,
    MONTHS_PER_YEAR,
    InvoiceAmounts,
    Window,
    Windows,
    WindowTotals,
    exclusion_window,
    is_audited,
    is_credit_note,
    monotributo_windows,
    recategorization_deadline,
    window_totals,
)

MAX_CATEGORY = "K"
CATEGORY_LETTERS = "ABCDEFGHIJK"
WARNING_PERCENT = Decimal(70)
DANGER_PERCENT = Decimal(90)
FULL_PERCENT = Decimal(100)
CENTS = Decimal("0.01")
DEFAULT_INCOME_TYPE = "services"

ExclusionLevel = Literal["safe", "warning", "danger"]
TableBasis = Literal["today", "deadline"]

NO_ACTIVITY = "Sin actividad en este período."
LESS_THAN_A_SEMESTER = (
    "No aplica: menos de un semestre calendario completo desde el inicio de actividad "
    "(se mantiene la categoría inicial)."
)


class InvoiceRecord(InvoiceAmounts, Protocol):
    """An invoice or a credit note, as the windows and the history peak read it."""
    invoice_number: str | None


@dataclass(frozen=True)
class CategoryTable:
    name: str
    valid_from: date
    limits: dict[str, Decimal]  # letter -> annual income limit for the user's income type

    @property
    def limit_k(self) -> Decimal:
        return self.limits[MAX_CATEGORY]


@dataclass(frozen=True)
class Profile:
    company_name: str | None
    current_category: str | None
    income_type: str
    activity_start_date: date | None


@dataclass(frozen=True)
class ExclusionPeak:
    """The locked invoice whose rolling total came closest to (or over) K."""
    issue_date: str
    invoice_number: str | None
    rolling_total: Decimal
    limit_k: Decimal
    percentage: Decimal

    @property
    def breached(self) -> bool:
        return self.rolling_total > self.limit_k


@dataclass(frozen=True)
class ExclusionCheck:
    totals: WindowTotals
    table: CategoryTable
    percentage: Decimal
    with_pending_percentage: Decimal
    status: ExclusionLevel
    peak: ExclusionPeak | None
    unjudged: tuple[str, ...]  # invoices with no category table at their issue date


@dataclass(frozen=True)
class RecategorizationCheck:
    totals: WindowTotals
    deadline: date
    applies: bool
    reason: str | None
    months_active: int | None  # None when the activity start date is not set
    annualized: bool
    computed_total: Decimal  # the figure compared with the table (annualized when it applies)
    table: CategoryTable | None
    table_basis: TableBasis
    projected_category: str | None
    exceeds_max: bool
    current_category: str | None
    current_limit: Decimal | None
    headroom_current: Decimal | None  # raw ARS still billable before leaving your category (< 0: over)
    headroom_next: Decimal | None  # raw ARS still billable before the projection moves up a category


@dataclass(frozen=True)
class CategoryRow:
    letter: str
    limit: Decimal
    is_current: bool
    is_projected: bool
    fits: bool | None  # current recategorization total within this limit (None: not applicable)


@dataclass(frozen=True)
class MonotributoStatus:
    today: date
    profile: Profile
    windows: Windows
    totals: dict[str, WindowTotals]  # by window key
    table: CategoryTable | None  # in force today (None before any table is loaded)
    exclusion: ExclusionCheck | None  # needs today's table
    current_recategorization: RecategorizationCheck
    last_recategorization: RecategorizationCheck
    categories: tuple[CategoryRow, ...]


# --- Pure rules -------------------------------------------------------------

def percent(part: Decimal, whole: Decimal) -> Decimal:
    return (part * FULL_PERCENT / whole).quantize(CENTS, ROUND_HALF_UP)


def exclusion_level(percentage: Decimal) -> ExclusionLevel:
    if percentage >= DANGER_PERCENT:
        return "danger"
    if percentage >= WARNING_PERCENT:
        return "warning"
    return "safe"


def table_at(tables: Iterable[CategoryTable], on: date) -> CategoryTable | None:
    """The table in force on `on`: the latest one that started on or before it.

    `tables` come in creation order (load_tables), so of two versions with the
    same start the one saved last wins: a later save replaced the earlier one.
    """
    in_force = None
    for table in tables:
        if table.valid_from <= on and (in_force is None or table.valid_from >= in_force.valid_from):
            in_force = table
    return in_force


def last_semester_start(end: date) -> date:
    """January 1 or July 1: the start of the calendar semester ending on `end`."""
    return date(end.year, end.month - MONTHS_PER_SEMESTER + 1, 1)


def months_active(start: date, end: date) -> int:
    """Calendar months from the start month through the end month, both counted (FAQ 139425)."""
    return (end.year - start.year) * MONTHS_PER_YEAR + end.month - start.month + 1


def projected_category(total: Decimal, table: CategoryTable) -> str:
    """Smallest category whose limit covers `total`; K when it covers none."""
    for letter in sorted(table.limits):
        if total <= table.limits[letter]:
            return letter
    return MAX_CATEGORY


def _next_letter(letter: str, table: CategoryTable) -> str | None:
    letters = sorted(table.limits)
    index = letters.index(letter)
    return letters[index + 1] if index + 1 < len(letters) else None


def _raw_headroom(limit: Decimal, months: int | None, annualized: bool, locked_total: Decimal) -> Decimal:
    """ARS that can still be invoiced in the window before `limit` is passed (rounded down)."""
    raw_limit = limit * months / MONTHS_PER_YEAR if annualized else limit
    return (raw_limit - locked_total).quantize(CENTS, ROUND_FLOOR)


def check_exclusion(
    totals: WindowTotals, table: CategoryTable, invoices: list[InvoiceRecord], tables: list[CategoryTable]
) -> ExclusionCheck:
    percentage = percent(totals.locked_total, table.limit_k)
    with_pending = percent(totals.locked_total + totals.pending_total, table.limit_k)

    # Art. 20 a): judged at each new income, against K of the table in force that day.
    # Credit notes are no income: they only take their invoice out of the rolling
    # totals that contain both (services/windows.py).
    locked = [inv for inv in invoices if is_audited(inv) and inv.issue_date]
    peak, unjudged, breached_in_window = None, [], False
    for inv in locked:
        if is_credit_note(inv):
            continue
        issued = date.fromisoformat(inv.issue_date)
        then = table_at(tables, issued)
        if then is None:
            unjudged.append(inv.invoice_number or inv.issue_date)
            continue
        rolling = window_totals(exclusion_window(issued), locked).locked_total
        candidate = ExclusionPeak(inv.issue_date, inv.invoice_number, rolling, then.limit_k, percent(rolling, then.limit_k))
        if peak is None or candidate.percentage > peak.percentage:
            peak = candidate
        breached_in_window |= candidate.breached and totals.window.contains(inv.issue_date)

    # An older breach stays visible in the peak; it doesn't set today's status
    status = "danger" if breached_in_window else exclusion_level(percentage)
    return ExclusionCheck(totals, table, percentage, with_pending, status, peak, tuple(sorted(unjudged)))


def check_recategorization(
    totals: WindowTotals, profile: Profile, table: CategoryTable | None, table_basis: TableBasis
) -> RecategorizationCheck:
    end = totals.window.date_to
    start = profile.activity_start_date
    months = months_active(start, end) if start else None

    def result(**fields) -> RecategorizationCheck:
        base = dict(
            totals=totals, deadline=recategorization_deadline(end), applies=True, reason=None,
            months_active=months, annualized=False, computed_total=totals.locked_total, table=table,
            table_basis=table_basis, projected_category=None, exceeds_max=False,
            current_category=profile.current_category, current_limit=None, headroom_current=None,
            headroom_next=None,
        )
        return RecategorizationCheck(**(base | fields))

    if months is not None and months <= 0:
        return result(applies=False, reason=NO_ACTIVITY)
    if start is not None and start > last_semester_start(end):
        return result(applies=False, reason=LESS_THAN_A_SEMESTER)

    annualized = months is not None and months < MONTHS_PER_YEAR
    computed = totals.locked_total * MONTHS_PER_YEAR / months if annualized else totals.locked_total
    if table is None:
        return result(annualized=annualized, computed_total=computed)

    projected = projected_category(computed, table)
    exceeds_max = computed > table.limit_k
    current_limit = table.limits.get(profile.current_category) if profile.current_category else None
    return result(
        annualized=annualized,
        computed_total=computed,
        projected_category=projected,
        exceeds_max=exceeds_max,
        current_limit=current_limit,
        headroom_current=(
            _raw_headroom(current_limit, months, annualized, totals.locked_total) if current_limit is not None else None
        ),
        headroom_next=(
            None if exceeds_max else _raw_headroom(table.limits[projected], months, annualized, totals.locked_total)
        ),
    )


def build_status(
    today: date, profile: Profile, invoices: Iterable[InvoiceRecord], tables: list[CategoryTable]
) -> MonotributoStatus:
    invoices = list(invoices)
    table = table_at(tables, today)  # None until a table is loaded from ARCA
    windows = monotributo_windows(today)
    totals = {w.key: window_totals(w, invoices) for w in windows.all()}

    current = check_recategorization(totals[windows.current_recategorization.key], profile, table, "today")
    last_window = windows.last_recategorization
    deadline = recategorization_deadline(last_window.date_to)
    # Recategorizing uses the table in force at the deadline (open question 2);
    # until that day comes, today's table is the best available.
    last = (
        check_recategorization(totals[last_window.key], profile, table_at(tables, deadline), "deadline")
        if deadline <= today
        else check_recategorization(totals[last_window.key], profile, table, "today")
    )

    categories = tuple(
        CategoryRow(
            letter=letter,
            limit=limit,
            is_current=letter == profile.current_category,
            is_projected=current.applies and letter == current.projected_category,
            fits=current.computed_total <= limit if current.applies else None,
        )
        for letter, limit in sorted(table.limits.items() if table else [])
    )
    return MonotributoStatus(
        today=today,
        profile=profile,
        windows=windows,
        totals=totals,
        table=table,
        exclusion=check_exclusion(totals[windows.exclusion.key], table, invoices, tables) if table else None,
        current_recategorization=current,
        last_recategorization=last,
        categories=categories,
    )


# --- Loading ----------------------------------------------------------------

def load_profile(conn: Session | Connection) -> Profile:
    row = conn.execute(select(UserSettings.__table__)).first()
    if row is None:
        return Profile(None, None, DEFAULT_INCOME_TYPE, None)
    start = row.activity_start_date
    return Profile(row.company_name, row.current_category, row.income_type, date.fromisoformat(start) if start else None)


def load_tables(conn: Session | Connection, income_type: str) -> list[CategoryTable]:
    column = "annual_income_limit_services" if income_type == "services" else "annual_income_limit_goods"
    versions = conn.execute(select(MonotributoCategoryVersion.__table__)).all()
    limits = conn.execute(select(MonotributoCategoryLimit.__table__)).all()
    return [
        CategoryTable(
            name=v.name,
            valid_from=date.fromisoformat(v.valid_from),
            limits={lim.category_letter: getattr(lim, column) for lim in limits if lim.version_id == v.id},
        )
        for v in sorted(versions, key=lambda v: (v.valid_from, v.created_at))
    ]


def load_invoices(conn: Session | Connection) -> list[InvoiceRecord]:
    """Every invoice and credit note with an issue date (the history peak needs all of them)."""
    return list(
        conn.execute(
            select(Invoice.__table__).where(Invoice.issue_date.isnot(None)).order_by(Invoice.issue_date)
        ).all()
    )


def load_status(conn: Session | Connection, today: date) -> MonotributoStatus:
    profile = load_profile(conn)
    return build_status(today, profile, load_invoices(conn), load_tables(conn, profile.income_type))


# --- JSON (the usage endpoint, and verify_deployment's expected value) ------

def money(value: Decimal | None) -> str | None:
    """Exact decimal string with cents; money never travels as a float."""
    return None if value is None else str(value.quantize(CENTS, ROUND_HALF_UP))


def _window_json(totals: WindowTotals) -> dict:
    w: Window = totals.window
    return {
        "key": w.key,
        "title": w.title,
        "period": w.period,
        "from": w.date_from.isoformat(),
        "to": w.date_to.isoformat(),
        "locked_total_ars": money(totals.locked_total),
        "locked_count": len(totals.locked),
        "pending_total_ars": money(totals.pending_total),
        "pending_count": len(totals.pending),
        "pending_without_amount": totals.pending_without_amount,
        "cancelled_count": len(totals.cancelled),
    }


def _recategorization_json(check: RecategorizationCheck) -> dict:
    return {
        "window": check.totals.window.key,
        "deadline": check.deadline.isoformat(),
        "applies": check.applies,
        "reason": check.reason,
        "months_active": check.months_active,
        "annualized": check.annualized,
        "computed_total_ars": money(check.computed_total),
        "table_name": check.table.name if check.table else None,
        "table_valid_from": check.table.valid_from.isoformat() if check.table else None,
        "table_basis": check.table_basis,
        "projected_category": check.projected_category,
        "exceeds_max": check.exceeds_max,
        "current_category": check.current_category,
        "current_limit_ars": money(check.current_limit),
        "headroom_current_ars": money(check.headroom_current),
        "headroom_next_ars": money(check.headroom_next),
    }


def _exclusion_json(exclusion: ExclusionCheck | None) -> dict | None:
    if exclusion is None:
        return None
    peak = exclusion.peak
    return {
        "window": exclusion.totals.window.key,
        "table_name": exclusion.table.name,
        "limit_k_ars": money(exclusion.table.limit_k),
        "percentage": float(exclusion.percentage),
        "with_pending_percentage": float(exclusion.with_pending_percentage),
        "status": exclusion.status,
        "peak": None if peak is None else {
            "issue_date": peak.issue_date,
            "invoice_number": peak.invoice_number,
            "rolling_total_ars": money(peak.rolling_total),
            "limit_k_ars": money(peak.limit_k),
            "percentage": float(peak.percentage),
            "breached": peak.breached,
        },
        "unjudged": list(exclusion.unjudged),
    }


def status_to_json(status: MonotributoStatus) -> dict:
    profile, table = status.profile, status.table
    return {
        "today": status.today.isoformat(),
        "company_name": profile.company_name,
        "income_type": profile.income_type,
        "current_category": profile.current_category,
        "activity_start_date": profile.activity_start_date.isoformat() if profile.activity_start_date else None,
        "table": {"name": table.name, "valid_from": table.valid_from.isoformat()} if table else None,
        "windows": {key: _window_json(totals) for key, totals in status.totals.items()},
        "exclusion": _exclusion_json(status.exclusion),
        "recategorizations": {
            "current": _recategorization_json(status.current_recategorization),
            "last": _recategorization_json(status.last_recategorization),
        },
        "categories": [
            {
                "category_letter": row.letter,
                "limit_ars": money(row.limit),
                "is_current": row.is_current,
                "is_projected": row.is_projected,
                "fits": row.fits,
            }
            for row in status.categories
        ],
    }
