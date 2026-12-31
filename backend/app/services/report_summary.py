"""
The Monotributo summary shared by the accountant exports: one block per
window, written as rows in the Excel "Summary" sheet and as text in the ZIP
README, and read back by verify_deployment. All three come from the same
MonotributoStatus, so they can't drift from the dashboard.
"""
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from app.services.monotributo_status import (
    CENTS,
    ExclusionCheck,
    MonotributoStatus,
    RecategorizationCheck,
)
from app.services.windows import WindowTotals

Kind = Literal["money", "percent", "int", "text"]
NOT_APPLICABLE = "—"
EXCLUSION_LEVELS = {"safe": "Sin riesgo", "warning": "Atención", "danger": "Peligro"}
TABLE_BASIS = {"today": "vigente hoy", "deadline": "vigente al vencimiento"}


@dataclass(frozen=True)
class SummaryRow:
    label: str
    value: Decimal | int | str | None
    kind: Kind

    def text(self) -> str:
        if self.value is None:
            return NOT_APPLICABLE
        if self.kind == "money":
            return f"ARS {ars(self.value)}"
        if self.kind == "percent":
            return f"{ars(self.value)} %"
        return str(self.value)


@dataclass(frozen=True)
class SummaryBlock:
    title: str
    rows: tuple[SummaryRow, ...]


def ars(value: Decimal) -> str:
    """es-AR number: 41.147.180,87"""
    text = f"{value.quantize(CENTS, ROUND_HALF_UP):,.2f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def _date(day: date) -> str:
    return f"{day:%d/%m/%Y}"


def _window_rows(totals: WindowTotals) -> list[SummaryRow]:
    return [
        SummaryRow("Desde", _date(totals.window.date_from), "text"),
        SummaryRow("Hasta", _date(totals.window.date_to), "text"),
        SummaryRow("Total facturas bloqueadas", totals.locked_total, "money"),
        SummaryRow("Facturas bloqueadas", len(totals.locked), "int"),
        SummaryRow("Anuladas por nota de crédito (no suman)", len(totals.cancelled), "int"),
        SummaryRow("Pendientes (sin bloquear, no suman)", len(totals.pending), "int"),
        SummaryRow("Total pendientes", totals.pending_total, "money"),
        SummaryRow("Pendientes sin importe", totals.pending_without_amount, "int"),
    ]


def _exclusion_rows(check: ExclusionCheck | None) -> list[SummaryRow]:
    if check is None:
        return [SummaryRow("Límite categoría K", None, "text")]
    peak = check.peak
    peak_text = (
        f"{ars(peak.percentage)} % al {_date(date.fromisoformat(peak.issue_date))} ({peak.invoice_number or 's/n'})"
        if peak else None
    )
    return [
        SummaryRow("Límite categoría K", check.table.limit_k, "money"),
        SummaryRow("Tabla de categorías", check.table.name, "text"),
        SummaryRow("Uso del límite K", check.percentage, "percent"),
        SummaryRow("Uso con pendientes", check.with_pending_percentage, "percent"),
        SummaryRow("Estado", EXCLUSION_LEVELS[check.status], "text"),
        SummaryRow("Máximo histórico", peak_text, "text"),
    ]


def _recategorization_rows(check: RecategorizationCheck) -> list[SummaryRow]:
    rows = [
        SummaryRow("Vencimiento", _date(check.deadline), "text"),
        SummaryRow("Aplica", "Sí" if check.applies else check.reason, "text"),
        SummaryRow("Meses de actividad", check.months_active, "int"),
    ]
    if not check.applies:
        return rows
    table = f"{check.table.name} ({TABLE_BASIS[check.table_basis]})" if check.table else None
    return rows + [
        SummaryRow("Total anualizado", check.computed_total if check.annualized else None, "money"),
        SummaryRow("Tabla de categorías", table, "text"),
        SummaryRow("Categoría proyectada", check.projected_category, "text"),
        SummaryRow("Tu categoría", check.current_category, "text"),
        SummaryRow("Margen en tu categoría", check.headroom_current, "money"),
        SummaryRow("Margen antes de la siguiente categoría", check.headroom_next, "money"),
    ]


def status_summary(status: MonotributoStatus) -> tuple[SummaryBlock, ...]:
    windows = status.windows
    return (
        SummaryBlock(
            windows.exclusion.label,
            tuple(_window_rows(status.totals[windows.exclusion.key]) + _exclusion_rows(status.exclusion)),
        ),
        SummaryBlock(
            windows.current_recategorization.label,
            tuple(
                _window_rows(status.totals[windows.current_recategorization.key])
                + _recategorization_rows(status.current_recategorization)
            ),
        ),
        SummaryBlock(
            windows.last_recategorization.label,
            tuple(
                _window_rows(status.totals[windows.last_recategorization.key])
                + _recategorization_rows(status.last_recategorization)
            ),
        ),
    )


def summary_text(status: MonotributoStatus) -> str:
    """The same blocks as plain text (ZIP README)."""
    parts = []
    for block in status_summary(status):
        lines = [block.title, "-" * len(block.title)]
        lines += [f"{row.label}: {row.text()}" for row in block.rows]
        parts.append("\n".join(lines))
    return "\n\n".join(parts)
