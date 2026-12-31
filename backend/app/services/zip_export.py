"""
ZIP exports: the accountant ZIP (locked invoices of the Monotributo windows,
PDFs by month, Excel report, README with the same per-window summary) and the
full backup (every invoice, PDFs by status, JSON data).

PDFs are read through storage and verified against their SHA-256: a mismatch
aborts the export rather than ship a bad PDF. A PDF missing from storage does
not abort it; the invoice is listed under "Missing PDFs" in README.txt so the
gap is visible to whoever opens the archive.
"""
import json
import logging
import zipfile
from dataclasses import dataclass
from datetime import date
from io import BytesIO
from typing import List

from app.models.invoice import CREDIT_NOTE, Invoice
from app.models.arca_issuance import ArcaIssuance
from app.models.invoice_template import InvoiceTemplate
from app.models.settings import UserSettings
from app.models.stored_file import StoredFile
from app.services.excel_report import ExcelReportGenerator
from app.services.monotributo_status import MonotributoStatus
from app.services.report_summary import summary_text
from app.services.storage import Storage, StorageNotFound, read_verified

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MissingPdf:
    invoice_id: str
    invoice_number: str | None
    issue_date: str | None

    def describe(self) -> str:
        number = self.invoice_number or "no number"
        issued = self.issue_date or "no issue date"
        return f"{number} ({issued}), invoice id {self.invoice_id}"


def read_invoice_pdf(
    storage: Storage, invoice: Invoice, stored_file: StoredFile | None, missing: list[MissingPdf]
) -> bytes | None:
    """PDF bytes, or None (recorded in `missing`) when storage has no object."""
    if stored_file is not None:
        try:
            return read_verified(storage, stored_file)
        except StorageNotFound:
            pass
    logger.warning("PDF missing from storage for invoice %s; listed in the export README", invoice.id)
    missing.append(MissingPdf(invoice.id, invoice.invoice_number, invoice.issue_date))
    return None


def missing_pdfs_section(missing: list[MissingPdf]) -> str:
    """README section listing invoices whose PDF could not be included."""
    if not missing:
        return ""
    lines = "\n".join(f"- {m.describe()}" for m in missing)
    return (
        "\nMissing PDFs\n------------\n"
        f"{len(missing)} invoice(s) are in this export without their PDF, which was not found in storage:\n"
        f"{lines}\n"
    )


def _safe(value: str | None, fallback: str = "unknown") -> str:
    return (value or fallback).replace("/", "-").replace("\\", "-")


def _file_number(inv: Invoice) -> str:
    """Number for a file name. A credit note has its own numbering, so it could repeat an invoice's."""
    prefix = "NC-" if inv.document_kind == CREDIT_NOTE else ""
    return prefix + _safe(inv.invoice_number)


class ZipExportGenerator:
    """Accountant ZIP: PDFs of the windows' locked invoices grouped by month, Excel report, README."""

    def __init__(
        self,
        invoices: List[Invoice],  # locked invoices inside the Monotributo windows
        stored_files: dict,  # {invoice_id: StoredFile}
        status: MonotributoStatus,
        storage: Storage,
    ):
        self.storage = storage
        self.invoices = invoices
        self.stored_files = stored_files
        self.status = status
        self.missing: list[MissingPdf] = []

    def generate(self) -> BytesIO:
        """Generate ZIP archive with PDFs grouped by month."""
        output = BytesIO()
        self.missing = []

        with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as zf:
            # Locked invoices always have an issue date; sort for stable output
            for inv in sorted(self.invoices, key=lambda i: (i.issue_date or "", i.invoice_number or "")):
                content = read_invoice_pdf(self.storage, inv, self.stored_files.get(inv.id), self.missing)
                if content is None:
                    continue
                # Format: YYYY-MM/YYYY-MM-DD_InvoiceNumber_Client.pdf
                folder = (inv.issue_date or "no-date")[:7]
                client = _safe((inv.client_name or "unknown")[:30])
                filename = f"{inv.issue_date}_{_file_number(inv)}_{client}.pdf"
                zf.writestr(f"{folder}/{filename}", content)

            excel = ExcelReportGenerator(invoices=self.invoices, status=self.status)
            zf.writestr("report.xlsx", excel.generate().getvalue())
            zf.writestr("README.txt", self._generate_readme())

        output.seek(0)
        return output

    def _generate_readme(self) -> str:
        """Generate README content for the ZIP."""
        company = self.status.profile.company_name or "Tevildo Export"
        date_from, date_to = self.status.windows.span

        return f"""Monotributo Invoice Export
==========================

Company: {company}
Generated: {self.status.today:%d/%m/%Y} (Argentina)
Invoices: {len(self.invoices)} locked invoices and credit notes issued {date_from:%d/%m/%Y} - {date_to:%d/%m/%Y},
the span of the Monotributo windows below. Unlocked invoices are counted as
pending and are not included. An invoice does not count in a window that also
holds its credit note (files named NC-...); the Invoices sheet says which.

{summary_text(self.status)}

Contents:
- PDFs organized by month (YYYY-MM folders)
- report.xlsx - Detailed Excel report (same windows; the Invoices sheet marks
  which windows each invoice counts in)
{missing_pdfs_section(self.missing)}
Generated by Tevildo
"""


def _money(value) -> float | None:
    return float(value) if value is not None else None


class BackupExportGenerator:
    """Full backup: every invoice (locked or not), PDFs by status, JSON data."""

    def __init__(
        self,
        invoices: List[Invoice],
        stored_files: dict,  # {invoice_id: StoredFile}
        user_settings: UserSettings | None,
        storage: Storage,
        today: date,
        templates: List[InvoiceTemplate] = (),
        issuances: List[ArcaIssuance] = (),
    ):
        self.invoices = invoices
        self.stored_files = stored_files
        self.user_settings = user_settings
        self.storage = storage
        self.today = today
        self.templates = templates
        self.issuances = issuances
        self.missing: list[MissingPdf] = []

    def generate(self) -> BytesIO:
        output = BytesIO()
        self.missing = []

        with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as zf:
            for inv in self.invoices:
                content = read_invoice_pdf(self.storage, inv, self.stored_files.get(inv.id), self.missing)
                if content is None:
                    continue
                status = inv.status or "unknown"
                issue_date = inv.issue_date or "no-date"
                zf.writestr(f"pdfs/{status}/{issue_date}_{_file_number(inv)}.pdf", content)

            zf.writestr("data/invoices.json", json.dumps([self._invoice_data(i) for i in self.invoices], indent=2))

            if self.user_settings:
                settings_data = {
                    "company_name": self.user_settings.company_name,
                    "current_category": self.user_settings.current_category,
                    "income_type": self.user_settings.income_type,
                    "activity_start_date": self.user_settings.activity_start_date,
                    "issuer_address": self.user_settings.issuer_address,
                    "gross_income_id": self.user_settings.gross_income_id,
                }
                zf.writestr("data/settings.json", json.dumps(settings_data, indent=2))

            zf.writestr("data/templates.json", json.dumps([self._template_data(t) for t in self.templates], indent=2))
            zf.writestr(
                "data/arca_issuances.json", json.dumps([self._issuance_data(i) for i in self.issuances], indent=2)
            )

            zf.writestr("README.txt", self._generate_readme())

        output.seek(0)
        return output

    @staticmethod
    def _invoice_data(inv: Invoice) -> dict:
        return {
            "id": inv.id,
            "status": inv.status,
            "invoice_type": inv.invoice_type,
            "invoice_number": inv.invoice_number,
            "issue_date": inv.issue_date,
            "client_name": inv.client_name,
            "client_tax_id": inv.client_tax_id,
            "currency": inv.currency,
            "total_original": _money(inv.total_original),
            "total_ars": _money(inv.total_ars),
            "fx_rate": _money(inv.fx_rate),
            "fx_date": inv.fx_date,
            "fx_source": inv.fx_source,
            "arca_environment": inv.arca_environment,
            "document_kind": inv.document_kind,
            "cancels_invoice_id": inv.cancels_invoice_id,
            "locked_at": inv.locked_at.isoformat() if inv.locked_at else None,
            "uploaded_at": inv.uploaded_at.isoformat() if inv.uploaded_at else None,
        }

    @staticmethod
    def _template_data(template: InvoiceTemplate) -> dict:
        data = {column.name: getattr(template, column.name) for column in InvoiceTemplate.__table__.columns}
        # Exact strings: a float could change the amount
        data["amount"] = f"{template.amount:.2f}" if template.amount is not None else None
        for name in ("created_at", "updated_at", "archived_at"):
            data[name] = data[name].isoformat() if data[name] else None
        return data

    @staticmethod
    def _issuance_data(issuance: ArcaIssuance) -> dict:
        """Every column; the request and ARCA's answer stay the JSON text they were stored as."""
        data = {column.name: getattr(issuance, column.name) for column in ArcaIssuance.__table__.columns}
        for name in ("created_at", "sent_at", "resolved_at"):
            data[name] = data[name].isoformat() if data[name] else None
        return data

    def _generate_readme(self) -> str:
        locked = len([i for i in self.invoices if i.locked_at])
        return f"""Tevildo Full Backup
===================

Backup Date: {self.today.strftime('%Y-%m-%d')}
Total Invoices: {len(self.invoices)}
Locked Invoices: {locked}

Contents:
- pdfs/ - All invoice PDFs organized by status
- data/invoices.json - Invoice data export
- data/settings.json - User settings
- data/templates.json - Invoice templates (archived ones included)
- data/arca_issuances.json - Every attempt to issue an invoice through ARCA (requests and answers)
{missing_pdfs_section(self.missing)}
To restore: Import the JSON files and copy PDFs to the data directory.
"""
