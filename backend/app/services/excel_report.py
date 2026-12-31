"""
Excel report generation service.

Accountant-ready workbook: the Monotributo windows (services/report_summary.py),
the locked invoices and credit notes of those windows with the windows each
one counts in, and a monthly breakdown. Amounts are written as Decimal, never
float. Cancellations follow the one rule of services/windows.py.
"""
from collections import defaultdict
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.models.invoice import Invoice
from app.services.monotributo_status import MonotributoStatus
from app.services.report_summary import NOT_APPLICABLE, status_summary
from app.services.windows import WindowTotals, cancelled_in, is_audited, is_credit_note

SUMMARY_SHEET = "Summary"
INVOICES_SHEET = "Invoices"
MONTHLY_SHEET = "Monthly Breakdown"
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
WINDOW_COLUMNS = {  # invoices sheet: does the invoice count in each window?
    "exclusion": "Exclusión",
    "current_recategorization": "Recat. en curso",
    "last_recategorization": "Última recat.",
}
COUNTS, DOES_NOT_COUNT, CANCELLED, CANCELS = "Sí", "No", "Anulada", "Anula"
DOCUMENT_LABELS = {True: "Nota de crédito", False: "Factura"}  # by is_credit_note


def counts_in(inv: Invoice, totals: WindowTotals) -> str:
    """What a listed document does in a window: counts, is cancelled in it, cancels in it, or neither."""
    cancelled = {doc.id for doc in totals.cancelled}
    if is_credit_note(inv):
        return CANCELS if inv.cancels_invoice_id in cancelled else DOES_NOT_COUNT
    if inv.id in cancelled:
        return CANCELLED
    return COUNTS if totals.window.contains(inv.issue_date) else DOES_NOT_COUNT


class ExcelReportGenerator:
    """Generates Excel reports for Monotributo tracking."""

    def __init__(self, invoices: list[Invoice], status: MonotributoStatus):
        self.invoices = invoices  # locked invoices and credit notes inside the windows, by issue date
        self.status = status
        self.wb = Workbook()

        # Styles
        self.header_font = Font(bold=True, size=12)
        self.title_font = Font(bold=True, size=14)
        self.currency_format = '#,##0.00'
        self.percent_format = '0.00'
        self.header_fill = PatternFill(start_color="E0E0E0", end_color="E0E0E0", fill_type="solid")
        self.thin_border = Border(
            left=Side(style='thin'),
            right=Side(style='thin'),
            top=Side(style='thin'),
            bottom=Side(style='thin')
        )

    def generate(self) -> BytesIO:
        """Generate the complete Excel report."""
        self.wb.remove(self.wb.active)
        self._create_summary_sheet()
        self._create_invoices_sheet()
        self._create_monthly_sheet()

        output = BytesIO()
        self.wb.save(output)
        output.seek(0)
        return output

    def _label(self, ws, row: int, label: str, value) -> None:
        ws[f'A{row}'] = label
        ws[f'A{row}'].font = self.header_font
        ws[f'B{row}'] = value

    def _create_summary_sheet(self):
        """Company data, then one block per Monotributo window."""
        ws = self.wb.create_sheet(SUMMARY_SHEET)
        profile = self.status.profile

        ws['A1'] = "Monotributo Income Report"
        ws['A1'].font = Font(bold=True, size=16)
        ws.merge_cells('A1:D1')

        row = 3
        self._label(ws, row, "Company:", profile.company_name or "Not set")
        self._label(ws, row + 1, "Income Type:", "Services" if profile.income_type == "services" else "Goods")
        self._label(ws, row + 2, "Current Category:", profile.current_category or "Not set")
        start = profile.activity_start_date
        self._label(ws, row + 3, "Inicio de actividad:", f"{start:%d/%m/%Y}" if start else "Not set")
        self._label(ws, row + 4, "Generado (fecha Argentina):", f"{self.status.today:%d/%m/%Y}")
        self._label(ws, row + 5, "Facturas listadas:", len(self.invoices))
        row += 6

        for block in status_summary(self.status):
            row += 1
            ws[f'A{row}'] = block.title
            ws[f'A{row}'].font = self.title_font
            for summary_row in block.rows:
                row += 1
                ws[f'A{row}'] = summary_row.label
                cell = ws[f'B{row}']
                cell.value = NOT_APPLICABLE if summary_row.value is None else summary_row.value
                if summary_row.value is not None and summary_row.kind == "money":
                    cell.number_format = self.currency_format
                elif summary_row.value is not None and summary_row.kind == "percent":
                    cell.number_format = self.percent_format
            row += 1

        ws.column_dimensions['A'].width = 45
        ws.column_dimensions['B'].width = 40

    def _header(self, ws, headers: list[str]) -> None:
        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.font = self.header_font
            cell.fill = self.header_fill
            cell.border = self.thin_border
            cell.alignment = Alignment(horizontal='center')

    def _create_invoices_sheet(self):
        """Every listed invoice and credit note, with what it does in each window."""
        ws = self.wb.create_sheet(INVOICES_SHEET)
        headers = [
            "Issue Date", "Invoice #", "Type", "Client", "Client Tax ID", "Currency",
            "Original Amount", "FX Rate", "Amount (ARS)", *WINDOW_COLUMNS.values(),
            "Documento", "Anula / anulada por",
        ]
        self._header(ws, headers)

        for row_num, inv in enumerate(self.invoices, 2):
            values = [
                inv.issue_date, inv.invoice_number or "", inv.invoice_type or "", inv.client_name or "",
                inv.client_tax_id or "", inv.currency or "ARS",
                inv.total_original, inv.fx_rate, inv.total_ars,
                *(counts_in(inv, self.status.totals[key]) for key in WINDOW_COLUMNS),
                DOCUMENT_LABELS[is_credit_note(inv)], self._counterpart(inv),
            ]
            for col, value in enumerate(values, 1):
                cell = ws.cell(row=row_num, column=col, value=value)
                cell.border = self.thin_border
            ws.cell(row=row_num, column=7).number_format = self.currency_format
            ws.cell(row=row_num, column=8).number_format = '#,##0.0000##'  # up to the 6 decimals ARCA takes
            ws.cell(row=row_num, column=9).number_format = self.currency_format

        widths = [12, 20, 8, 30, 15, 10, 18, 12, 18, 12, 16, 14, 16, 22]
        for col, width in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(col)].width = width

    def _counterpart(self, inv: Invoice) -> str:
        """Number of the invoice a credit note cancels, or of the credit note that cancels an invoice."""
        other = inv.cancels if is_credit_note(inv) else inv.cancelled_by
        if other is None or other.locked_at is None:
            return ""
        return other.invoice_number or ""

    def _create_monthly_sheet(self):
        """
        Listed invoices by month, with a running total.

        The whole listing is taken as one period for the credit-note rule: an
        invoice whose credit note is listed too is left out of its month, and
        credit notes themselves are never added or subtracted.
        """
        ws = self.wb.create_sheet(MONTHLY_SHEET)
        counts: dict[str, int] = defaultdict(int)
        totals: dict[str, Decimal] = defaultdict(Decimal)
        cancelled = cancelled_in(self.invoices)
        for inv in self.invoices:
            if is_credit_note(inv) or inv.id in cancelled:
                continue
            if not is_audited(inv):
                continue  # listed in the Invoices sheet, but has no amount to add
            year_month = inv.issue_date[:7]  # locked invoices always have an issue date
            counts[year_month] += 1
            totals[year_month] += inv.total_ars

        self._header(ws, ["Month", "Invoice Count", "Total (ARS)", "Cumulative Total"])
        cumulative = Decimal(0)
        for row_num, month in enumerate(sorted(totals), 2):
            cumulative += totals[month]
            year, month_num = month.split("-")
            ws.cell(row=row_num, column=1, value=f"{MONTH_NAMES[int(month_num) - 1]} {year}")
            ws.cell(row=row_num, column=2, value=counts[month])
            ws.cell(row=row_num, column=3, value=totals[month]).number_format = self.currency_format
            ws.cell(row=row_num, column=4, value=cumulative).number_format = self.currency_format
            for col in range(1, 5):
                ws.cell(row=row_num, column=col).border = self.thin_border

        for col, width in zip("ABCD", (15, 15, 18, 18)):
            ws.column_dimensions[col].width = width
