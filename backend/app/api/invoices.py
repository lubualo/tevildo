"""
Invoice API endpoints.
"""
import uuid
import time
from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, UploadFile, File, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.models import Invoice, StoredFile, InvoiceParseAttempt
from app.models.invoice import CREDIT_NOTE, INVOICE
from app.services.arca.credit_note import live_credit_note
from app.services.storage import (
    Storage,
    StorageIntegrityError,
    StorageNotFound,
    get_storage,
    read_verified,
    sha256_hex,
)
from app.api.schemas import InvoiceResponse, InvoiceListResponse, UploadResponse, FileInfo, InvoiceUpdate
from app.services.invoice_rules import (
    credit_note_lock_problem,
    describe_missing,
    link_problem,
    missing_lock_fields,
)
from app.services.pdf_parser import InvoiceParser

router = APIRouter(prefix="/api/invoices", tags=["invoices"])

# Vercel Functions reject request bodies over 4.5 MB; keep uploads under that.
MAX_UPLOAD_BYTES = 4 * 1024 * 1024

@router.get("", response_model=InvoiceListResponse)
async def list_invoices(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db)
):
    """
    List all invoices with pagination.

    Returns invoices ordered by upload date (newest first).
    """
    invoices = (
        db.query(Invoice)
        # One query per relationship for the page, not one per invoice
        .options(
            selectinload(Invoice.issuance), selectinload(Invoice.cancels), selectinload(Invoice.cancelled_by)
        )
        .order_by(Invoice.uploaded_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )

    return InvoiceListResponse(
        invoices=[InvoiceResponse.model_validate(inv) for inv in invoices],
        total=db.query(Invoice).count(),
        skip=skip,
        limit=limit,
    )

@router.get("/{invoice_id}", response_model=InvoiceResponse)
async def get_invoice(
    invoice_id: str,
    db: Session = Depends(get_db)
):
    """
    Get a single invoice by ID.

    Returns full invoice details including all fields.
    """
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(
            status_code=404,
            detail=f"No existe la factura {invoice_id}."
        )

    return InvoiceResponse.model_validate(invoice)

@router.get("/{invoice_id}/pdf")
async def get_invoice_pdf(
    invoice_id: str,
    db: Session = Depends(get_db),
    storage: Storage = Depends(get_storage),
):
    """
    Serve the PDF file for an invoice.

    Returns the raw PDF file for browser viewing.
    """
    # Get the invoice
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(
            status_code=404,
            detail=f"No existe la factura {invoice_id}."
        )

    # Get the stored file
    stored_file = db.query(StoredFile).filter(StoredFile.id == invoice.stored_file_id).first()

    if not stored_file:
        raise HTTPException(
            status_code=404,
            detail=f"No se encontró el PDF de la factura {invoice_id}."
        )

    # Read from storage and verify against the recorded SHA-256
    try:
        content = read_verified(storage, stored_file)
    except StorageNotFound:
        raise HTTPException(
            status_code=404,
            detail=f"No se encontró el PDF de la factura {invoice_id}."
        )
    except StorageIntegrityError:
        raise HTTPException(
            status_code=500,
            detail="El PDF guardado no pasó la verificación de integridad."
        )

    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
        }
    )

@router.get("/{invoice_id}/parse-attempts", response_model=list)
async def get_parse_attempts(
    invoice_id: str,
    db: Session = Depends(get_db)
):
    """
    Get all parse attempts for an invoice.

    Returns the parsing history, most recent first.
    """
    attempts = (
        db.query(InvoiceParseAttempt)
        .filter(InvoiceParseAttempt.invoice_id == invoice_id)
        .order_by(InvoiceParseAttempt.created_at.desc())
        .all()
    )

    # Convert to dict for JSON response
    result = []
    for attempt in attempts:
        import json

        # Parse the extracted_json string back to dict
        try:
            extracted_data = eval(attempt.extracted_json) if attempt.extracted_json else {}
        except:
            extracted_data = {}

        result.append({
            "id": attempt.id,
            "created_at": attempt.created_at,
            "parser_name": attempt.parser_name,
            "confidence": attempt.confidence,
            "warnings": attempt.warnings,
            "extracted_data": extracted_data,
        })

    return result

@router.post("/{invoice_id}/lock", response_model=InvoiceResponse)
async def lock_invoice(
    invoice_id: str,
    db: Session = Depends(get_db)
):
    """
    Lock an invoice to make it immutable.

    Once locked, the invoice cannot be updated or deleted.
    This is critical for audit-safety and regulatory compliance.
    Only complete invoices can be locked (see services/invoice_rules.py):
    an incomplete one returns 422 listing the missing fields.
    """
    # Get the invoice
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(
            status_code=404,
            detail=f"No existe la factura {invoice_id}."
        )

    # Check if already locked
    if invoice.locked_at is not None:
        raise HTTPException(
            status_code=400,
            detail=f"La factura ya está bloqueada (desde {invoice.locked_at})."
        )

    missing = missing_lock_fields(invoice)
    if missing:
        raise HTTPException(
            status_code=422,
            detail=f"No se puede bloquear: faltan datos ({describe_missing(missing)}). Completalos y guardá primero.",
        )
    if invoice.document_kind == CREDIT_NOTE:
        problem = credit_note_lock_problem(invoice, invoice.cancels)
        if problem:
            raise HTTPException(status_code=422, detail=f"No se puede bloquear: {problem}")

    # Lock the invoice with current timestamp
    invoice.locked_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(invoice)

    return InvoiceResponse.model_validate(invoice)

@router.post("/upload", response_model=UploadResponse)
async def upload_invoice(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    storage: Storage = Depends(get_storage),
):
    """
    Upload an invoice PDF.

    Creates a StoredFile record and an Invoice record in UPLOADED state.
    Then parses the PDF to extract invoice data.
    """
    # Validate file type
    if not file.content_type == "application/pdf":
        raise HTTPException(
            status_code=400,
            detail="Solo se aceptan archivos PDF."
        )

    # Read at most one byte past the limit, so oversized uploads aren't buffered whole
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    file_size = len(content)

    if file_size > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"El archivo pesa más de {MAX_UPLOAD_BYTES // (1024 * 1024)} MB."
        )
    if file_size == 0:
        raise HTTPException(status_code=400, detail="El archivo está vacío.")

    # The declared content type is client-controlled: check the PDF signature too
    if not content.startswith(b"%PDF-"):
        raise HTTPException(
            status_code=400,
            detail="Solo se aceptan archivos PDF."
        )

    # Generate UUIDs
    file_id = str(uuid.uuid4())
    invoice_id = str(uuid.uuid4())

    # Calculate SHA256 hash
    sha256_hash = sha256_hex(content)

    # Storage key (organized by upload date); same key on disk and in Blob
    now = datetime.now(timezone.utc)
    relative_path = f"invoices/{now:%Y}/{now:%m}/{file_id}.pdf"

    # Store the file before the DB row, so a row never points at a missing file
    storage.put(relative_path, content, "application/pdf")

    # Create StoredFile record
    stored_file = StoredFile(
        id=file_id,
        relative_path=relative_path,
        sha256=sha256_hash,
        mime_type=file.content_type,
        byte_size=file_size,
    )
    db.add(stored_file)

    # Create Invoice record
    invoice = Invoice(
        id=invoice_id,
        status="UPLOADED",
        stored_file_id=file_id,
    )
    db.add(invoice)

    # Commit to database
    db.commit()
    db.refresh(invoice)

    # Parse the PDF to extract invoice data
    try:
        parse_start = time.time()
        
        parser = InvoiceParser(content)
        parse_result = parser.parse()

        parse_duration = time.time() - parse_start
        print(f"⏱️  PDF parsing took {parse_duration:.3f} seconds for invoice {invoice_id}")
        
        # Create parse attempt record
        parse_attempt = InvoiceParseAttempt(
            id=str(uuid.uuid4()),
            invoice_id=invoice_id,
            parser_name="pdfplumber_v1",
            confidence=parse_result.get("confidence", 0.0),
            warnings=f"Parse time: {parse_duration:.3f}s" if parse_duration > 2.0 else None,  # ← Add timing to warnings if slow
            extracted_json=str(parse_result),  # Store full result as JSON string
        )
        db.add(parse_attempt)

        # What the PDF is, is taken from the parser right away (the amounts are
        # not): a credit note left as an invoice could be locked as income, and
        # as a credit note it can't be locked until it is linked to its invoice.
        # The review page shows it and lets the user change it.
        if parse_result.get("document_kind") == CREDIT_NOTE:
            invoice.document_kind = CREDIT_NOTE

        # Update invoice status based on confidence
        if parse_result.get("success") and parse_result.get("confidence", 0) >= 0.7:
            invoice.status = "PARSED"
            invoice.parsed_at = datetime.now(timezone.utc)
        elif parse_result.get("success"):
            invoice.status = "NEEDS_REVIEW"
            invoice.parsed_at = datetime.now(timezone.utc)
        # else: keep status as "UPLOADED" (parsing failed)

        db.commit()
        db.refresh(invoice)

    except Exception as e:
        # If parsing fails, don't block the upload
        # Just log the error and keep invoice as UPLOADED
        print(f"Warning: Failed to parse invoice {invoice_id}: {e}")
        # Could save error to parse_attempt table here

    return UploadResponse(
        id=invoice.id,
        status=invoice.status,
        uploaded_at=invoice.uploaded_at,
        file=FileInfo(
            id=stored_file.id,
            path=relative_path,
            size=file_size,
            sha256=sha256_hash,
        )
    )

@router.put("/{invoice_id}", response_model=InvoiceResponse)
async def update_invoice(
    invoice_id: str,
    update_data: InvoiceUpdate,
    db: Session = Depends(get_db)
):
    """
    Update invoice fields.

    Only unlocked invoices can be updated.
    Only provided fields are updated (partial update).
    """
    # Get the invoice
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(
            status_code=404,
            detail=f"No existe la factura {invoice_id}."
        )

    # Check if locked
    if invoice.locked_at is not None:
        raise HTTPException(
            status_code=400,
            detail=f"La factura está bloqueada (desde {invoice.locked_at}): no se puede modificar."
        )

    # Update only provided fields
    update_dict = update_data.model_dump(exclude_unset=True)
    if update_dict.get("document_kind", "") is None:
        del update_dict["document_kind"]  # the column is NOT NULL: null means "leave it"
    _check_cancellation(db, invoice, update_dict)

    for field, value in update_dict.items():
        setattr(invoice, field, value)

    # CRITICAL: Auto-set fx_date to match issue_date for audit-safety
    # Exchange rates must reflect the date when the invoice was issued, not when uploaded
    # Only set fx_date if there's an fx_rate (otherwise it's irrelevant)
    if invoice.issue_date and invoice.fx_rate:
        invoice.fx_date = invoice.issue_date

    db.commit()
    db.refresh(invoice)

    return InvoiceResponse.model_validate(invoice)

def _check_cancellation(db: Session, invoice: Invoice, update: dict) -> None:
    """
    Refuse (422) an update that would leave the credit-note link inconsistent.

    `update` is adjusted in place: an invoice keeps no link, so turning a
    credit note back into an invoice clears it.
    """
    kind = update.get("document_kind", invoice.document_kind)
    if kind == INVOICE:
        if update.get("cancels_invoice_id") is not None:
            raise HTTPException(status_code=422, detail="Solo una nota de crédito puede anular una factura.")
        if invoice.cancels_invoice_id is not None:
            update["cancels_invoice_id"] = None
        return
    if invoice.cancelled_by is not None:
        raise HTTPException(
            status_code=422,
            detail="Esta factura tiene una nota de crédito que la anula: no puede ser ella misma una nota de crédito.",
        )
    target_id = update.get("cancels_invoice_id")
    if target_id is None or target_id == invoice.cancels_invoice_id:
        return
    if target_id == invoice.id:
        raise HTTPException(status_code=422, detail="Una nota de crédito no puede anularse a sí misma.")
    target = db.query(Invoice).filter(Invoice.id == target_id).first()
    if target is None:
        raise HTTPException(status_code=422, detail="No existe la factura que querés anular.")
    problem = link_problem(target, already_cancelled=target.cancelled_by is not None)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    if target.issuance is not None and live_credit_note(db, target.issuance.id) is not None:
        raise HTTPException(
            status_code=422,
            detail="Esa factura tiene una nota de crédito emitida desde Tevildo. Mirala en Emisiones.",
        )


@router.delete("/{invoice_id}")
async def delete_invoice(
    invoice_id: str,
    db: Session = Depends(get_db),
    storage: Storage = Depends(get_storage),
):
    """
    Delete an unlocked invoice and its associated stored file.

    Locked invoices are permanent audit records and cannot be deleted (400).
    Parse attempts are removed with the invoice; the stored object is
    removed after the database commit.
    """
    # Find the invoice
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(
            status_code=404,
            detail=f"No existe la factura {invoice_id}."
        )

    if invoice.locked_at is not None:
        raise HTTPException(
            status_code=400,
            detail="Las facturas bloqueadas no se pueden eliminar.",
        )
    if invoice.cancelled_by is not None:
        raise HTTPException(
            status_code=400,
            detail="Esta factura tiene una nota de crédito asociada. Desvinculá o eliminá primero la nota de crédito.",
        )

    # Get the stored file before deleting
    stored_file = db.query(StoredFile).filter(StoredFile.id == invoice.stored_file_id).first()

    # Delete invoice (cascades to invoice_parse_attempt and invoice_tag due to FK constraints)
    db.delete(invoice)

    # Delete stored_file record
    if stored_file:
        db.delete(stored_file)

    db.commit()

    # Remove the file only after the DB commit: a failure here leaves an
    # orphaned object, never a row pointing at a missing file.
    if stored_file:
        storage.delete(stored_file.relative_path)

    return {"message": f"Invoice {invoice_id} deleted successfully"}
