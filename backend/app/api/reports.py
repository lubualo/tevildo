"""
Reports API endpoints.

Generates downloadable reports for accountants. The Excel and the accountant
ZIP cover the locked invoices of the Monotributo windows, computed by the
same service as the dashboard (services/monotributo_status.py).
"""
import re
import unicodedata

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.invoice import Invoice
from app.models.arca_issuance import ArcaIssuance
from app.models.invoice_template import InvoiceTemplate
from app.models.settings import UserSettings
from app.models.stored_file import StoredFile
from app.services.excel_report import ExcelReportGenerator
from app.services.monotributo_status import MonotributoStatus, load_status
from app.services.storage import Storage, get_storage
from app.services.windows import argentina_today
from app.services.zip_export import BackupExportGenerator, ZipExportGenerator

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _company_slug(company_name: str | None) -> str:
    """ASCII only: a header can't carry "Pérez" (latin-1 at best), so accents are dropped."""
    ascii_name = unicodedata.normalize("NFKD", company_name or "").encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    return slug or "tevildo"


def _accountant_export(db: Session) -> tuple[MonotributoStatus, list[Invoice]]:
    """The status of today's windows, and the locked invoices inside them."""
    status = load_status(db, argentina_today())
    date_from, date_to = status.windows.span
    invoices = (
        db.query(Invoice)
        .filter(
            Invoice.locked_at.isnot(None),
            Invoice.issue_date >= date_from.isoformat(),
            Invoice.issue_date <= date_to.isoformat(),
        )
        .order_by(Invoice.issue_date, Invoice.invoice_number)
        .all()
    )
    return status, invoices


@router.get("/excel")
async def export_excel_report(db: Session = Depends(get_db)):
    """
    Generate and download Excel report with invoice summary.

    Includes:
    - Summary sheet: one block per Monotributo window (exclusion, current and
      last recategorization)
    - Locked invoices of those windows, marking which windows each counts in
    - Monthly breakdown with cumulative totals
    """
    status, invoices = _accountant_export(db)
    excel_file = ExcelReportGenerator(invoices=invoices, status=status).generate()

    filename = f"{_company_slug(status.profile.company_name)}-monotributo-{status.today:%Y-%m}.xlsx"
    return StreamingResponse(
        excel_file,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


@router.get("/zip")
async def export_zip_with_pdfs(
    db: Session = Depends(get_db),
    storage: Storage = Depends(get_storage),
):
    """
    Generate ZIP archive with invoice PDFs grouped by month.

    Includes:
    - PDFs of the windows' locked invoices in YYYY-MM folders
    - Excel summary report
    - README with the same per-window summary
    """
    status, invoices = _accountant_export(db)
    stored_files = {}
    for inv in invoices:
        sf = db.query(StoredFile).filter(StoredFile.id == inv.stored_file_id).first()
        if sf:
            stored_files[inv.id] = sf

    zip_file = ZipExportGenerator(
        invoices=invoices, stored_files=stored_files, status=status, storage=storage
    ).generate()

    filename = f"{_company_slug(status.profile.company_name)}-invoices-{status.today:%Y-%m}.zip"
    return StreamingResponse(
        zip_file,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


@router.get("/backup")
async def export_full_backup(
    db: Session = Depends(get_db),
    storage: Storage = Depends(get_storage),
):
    """
    Generate complete backup ZIP with ALL data.

    Includes:
    - All invoice PDFs (not just locked, not filtered by date)
    - Invoice and settings data as JSON
    - README with backup details (and any PDFs missing from storage)
    """
    today = argentina_today()
    all_invoices = db.query(Invoice).order_by(Invoice.issue_date.desc()).all()
    user_settings = db.query(UserSettings).first()

    stored_files = {}
    for inv in all_invoices:
        sf = db.query(StoredFile).filter(StoredFile.id == inv.stored_file_id).first()
        if sf:
            stored_files[inv.id] = sf

    output = BackupExportGenerator(
        invoices=all_invoices,
        stored_files=stored_files,
        user_settings=user_settings,
        storage=storage,
        today=today,
        templates=db.query(InvoiceTemplate).order_by(InvoiceTemplate.created_at).all(),
        issuances=db.query(ArcaIssuance).order_by(ArcaIssuance.created_at).all(),
    ).generate()

    company_name = user_settings.company_name if user_settings else None
    filename = f"{_company_slug(company_name)}-backup-{today.strftime('%Y-%m-%d')}.zip"

    return StreamingResponse(
        output,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )
