"""
What issuing an invoice would do to the Monotributo figures (the issue preview),
and what cancelling one with a credit note would (check_cancellation, below).

The candidate invoice is added as if it were locked, and so is every pending
invoice that has an ARS amount: the projection is pessimistic, like the
windows (services/windows.py). Two questions:

- Exclusión: would the rolling total pass K? It is judged at the candidate's
  own date (art. 20 a: at each new income) and at today's, against the table
  in force on each day. Passing K needs an explicit acknowledgement to issue.
- Recategorización: which category does the current semester window project,
  before and after, and where does its total sit on the category table (the
  ladder)? Information only.

Cancelling: the credit note is added as if it were locked, and the same
figures are compared. They only go down, and only in the windows that hold
both the invoice and its credit note (services/windows.py, window_totals).

Pure on top of build_status(); load_issue_check() and
load_cancellation_check() read what they need.
"""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_FLOOR, Decimal
from types import SimpleNamespace

from sqlalchemy.orm import Session

from app.services.monotributo_status import (
    CategoryTable,
    ExclusionLevel,
    InvoiceRecord,
    Profile,
    build_status,
    exclusion_level,
    load_invoices,
    load_profile,
    load_tables,
    percent,
    table_at,
)
from app.models.invoice import CREDIT_NOTE, INVOICE
from app.services.windows import exclusion_window, is_credit_note, window_totals

CANDIDATE_LABEL = "(esta factura)"
CREDIT_NOTE_LABEL = "(esta nota de crédito)"
CANDIDATE_ID = "candidate"  # no stored invoice has it: ids are UUIDs
CENTS = Decimal("0.01")


@dataclass(frozen=True)
class CategoryLadder:
    """The current recategorization total on the category table, without and with the invoice."""

    limits: dict[str, Decimal]  # letter -> annual limit, A to K
    total_before: Decimal  # the figure compared with the table (annualized when it applies)
    total_after: Decimal
    annualized: bool


@dataclass(frozen=True)
class IssueCheck:
    judged: bool  # False: no category table in force (load the categories first)
    limit_k: Decimal | None
    total_before: Decimal  # rolling exclusion total today, pending counted
    total_after: Decimal
    percent_before: Decimal | None
    percent_after: Decimal | None
    level_after: ExclusionLevel | None
    # K is passed on one of the judged days. An invoice then needs an explicit acknowledgement; a
    # credit note only says so (with left_to_k >= 0, it was passed on an earlier day, not today)
    exceeds_k: bool
    category_before: str | None  # projected by the current recategorization window
    category_after: str | None
    # What is left once this invoice is issued (pessimistic, like the totals above)
    left_to_k: Decimal | None  # ARS still billable before passing K (< 0: over)
    category_left: Decimal | None  # ARS still billable before the projection moves up a category
    ladder: CategoryLadder | None  # None: the recategorization has nothing to compare


def _pessimistic(invoices: list[InvoiceRecord], locked_at: datetime) -> list:
    """
    Every invoice with an ARS amount counted as if locked.

    Credit notes keep their own lock: treating an unlocked one as locked would
    take its invoice out of the totals, which is the optimistic side.
    """
    return [
        SimpleNamespace(
            id=inv.id, issue_date=inv.issue_date, total_ars=inv.total_ars, invoice_number=inv.invoice_number,
            document_kind=inv.document_kind, cancels_invoice_id=inv.cancels_invoice_id,
            locked_at=inv.locked_at or (
                locked_at if inv.total_ars is not None and not is_credit_note(inv) else None
            ),
        )
        for inv in invoices
    ]


def _rolling(records: list, on: date) -> Decimal:
    return window_totals(exclusion_window(on), records).locked_total


def _passes_k(records: list, tables: list[CategoryTable], on: date) -> bool:
    table = table_at(tables, on)
    return table is not None and _rolling(records, on) > table.limit_k


def check_issue(
    today: date,
    profile: Profile,
    invoices: list[InvoiceRecord],
    tables: list[CategoryTable],
    issue_date: date,
    total_ars: Decimal,
    now: datetime,
) -> IssueCheck:
    before = _pessimistic(invoices, now)
    candidate = SimpleNamespace(
        id=CANDIDATE_ID, issue_date=issue_date.isoformat(), total_ars=total_ars, invoice_number=CANDIDATE_LABEL,
        document_kind=INVOICE, cancels_invoice_id=None, locked_at=now,
    )
    return _compare(today, profile, before, [*before, candidate], tables, judged_on={issue_date, today})


def check_cancellation(
    today: date,
    profile: Profile,
    invoices: list[InvoiceRecord],
    tables: list[CategoryTable],
    invoice_id: str,
    issue_date: date,
    total_ars: Decimal,
    now: datetime,
) -> IssueCheck:
    """
    The same figures, without and with a locked credit note for `invoice_id`
    dated `issue_date`. Passing K is judged like on the dashboard
    (monotributo_status.check_exclusion): also on the date of every invoice in
    today's window, because a later credit note doesn't undo having passed it.
    """
    before = _pessimistic(invoices, now)
    window = exclusion_window(today)
    invoiced_on = {
        date.fromisoformat(inv.issue_date) for inv in before
        if inv.issue_date and not is_credit_note(inv) and window.contains(inv.issue_date)
    }
    credit_note = SimpleNamespace(
        id=CANDIDATE_ID, issue_date=issue_date.isoformat(), total_ars=total_ars, invoice_number=CREDIT_NOTE_LABEL,
        document_kind=CREDIT_NOTE, cancels_invoice_id=invoice_id, locked_at=now,
    )
    return _compare(today, profile, before, [*before, credit_note], tables, judged_on={today} | invoiced_on)


def _compare(
    today: date, profile: Profile, before: list, after: list, tables: list[CategoryTable], judged_on: set[date],
) -> IssueCheck:
    """The figures of `before` and `after`; passing K is judged on each day of `judged_on`."""
    status_before = build_status(today, profile, before, tables)
    status_after = build_status(today, profile, after, tables)
    table = table_at(tables, today)
    total_before, total_after = _rolling(before, today), _rolling(after, today)

    def projected(status) -> str | None:
        check = status.current_recategorization
        return check.projected_category if check.applies else None

    exceeds_k = any(_passes_k(after, tables, on) for on in judged_on)
    recategorization_before = status_before.current_recategorization
    recategorization_after = status_after.current_recategorization
    ladder = (
        CategoryLadder(
            limits=recategorization_after.table.limits,
            total_before=recategorization_before.computed_total,
            total_after=recategorization_after.computed_total,
            annualized=recategorization_after.annualized,
        )
        if recategorization_after.applies and recategorization_after.table is not None
        else None
    )
    return IssueCheck(
        judged=table is not None,
        limit_k=table.limit_k if table else None,
        total_before=total_before,
        total_after=total_after,
        percent_before=percent(total_before, table.limit_k) if table else None,
        percent_after=percent(total_after, table.limit_k) if table else None,
        level_after=(
            None if table is None else "danger" if exceeds_k else exclusion_level(percent(total_after, table.limit_k))
        ),
        exceeds_k=exceeds_k,
        category_before=projected(status_before),
        category_after=projected(status_after),
        left_to_k=(table.limit_k - total_after).quantize(CENTS, ROUND_FLOOR) if table else None,
        category_left=recategorization_after.headroom_next if recategorization_after.applies else None,
        ladder=ladder,
    )


def load_issue_check(db: Session, today: date, issue_date: date, total_ars: Decimal, now: datetime) -> IssueCheck:
    profile = load_profile(db)
    return check_issue(
        today, profile, load_invoices(db), load_tables(db, profile.income_type), issue_date, total_ars, now
    )


def load_cancellation_check(
    db: Session, today: date, invoice_id: str, issue_date: date, total_ars: Decimal, now: datetime,
) -> IssueCheck:
    profile = load_profile(db)
    return check_cancellation(
        today, profile, load_invoices(db), load_tables(db, profile.income_type), invoice_id, issue_date, total_ars,
        now,
    )
