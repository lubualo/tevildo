"""
The PDF of an invoice Tevildo issued through ARCA, in the shape of ARCA's own
(letter box with the type code, issuer, client, item, totals, CAE and QR).

Deterministic: the same document always gives the same bytes (reportlab's
invariant mode), so the PDF can be rebuilt from what was stored.

The QR follows ARCA's specification (RG 4892; "Especificaciones del QR",
2025-02): the URL https://www.arca.gob.ar/fe/qr/?p= followed by the invoice
data as JSON (version 1), Base64-encoded. Invoices from ARCA's test
environment carry "COMPROBANTE DE PRUEBA – SIN VALIDEZ FISCAL".
"""
import base64
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from io import BytesIO

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import Color, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

QR_URL = "https://www.arca.gob.ar/fe/qr/"
QR_VERSION = 1
CAE_AUTHORIZATION = "E"  # tipoCodAut: "E" for a CAE, "A" for a CAEA
INVOICE_CODES = {"E": 19, "C": 11}  # ARCA's tipo de comprobante
ARCA_CURRENCIES = {"USD": "DOL", "ARS": "PES"}
ENGLISH = 2  # Idioma_cbte
TEST_LEGEND = "COMPROBANTE DE PRUEBA – SIN VALIDEZ FISCAL"
ISSUER_IVA_CONDITION = "Responsable Monotributo"

PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 36
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
LINE = 13
QR_SIZE = 96
GREY = Color(0.45, 0.45, 0.45)
WATERMARK = Color(0.8, 0.1, 0.1, alpha=0.18)

_SPANISH = {
    "invoice": "FACTURA", "code": "COD.", "point_of_sale": "Punto de venta", "number": "Comp. Nro",
    "issue_date": "Fecha de emisión", "cuit": "CUIT", "gross_income": "Ingresos Brutos",
    "activity_start": "Inicio de actividades", "name": "Razón social", "address": "Domicilio comercial",
    "iva": "Condición frente al IVA", "period_from": "Período facturado desde", "period_to": "hasta",
    "payment_due": "Fecha de vto. para el pago", "client": "Apellido y nombre / Razón social",
    "client_address": "Domicilio", "country": "País de destino", "tax_id": "ID impositivo",
    "payment": "Forma de pago", "description": "Descripción", "quantity": "Cantidad", "unit": "U. medida",
    "unit_price": "Precio unit.", "subtotal": "Subtotal", "units": "unidades", "total": "Importe total",
    "currency": "Moneda", "rate": "Tipo de cambio", "same_currency": "Se cancela en la misma moneda extranjera: Sí",
    "notes": "Observaciones", "cae": "CAE N°", "cae_due": "Fecha de vto. de CAE", "authorized": "Comprobante autorizado",
}
_ENGLISH = {
    **_SPANISH,
    "invoice": "INVOICE", "point_of_sale": "Point of sale", "number": "Invoice No.", "issue_date": "Issue date",
    "gross_income": "Gross income tax ID", "activity_start": "Activity start", "name": "Company name",
    "address": "Address", "iva": "VAT status", "period_from": "Service period from", "period_to": "to",
    "payment_due": "Payment due", "client": "Customer", "client_address": "Address", "country": "Country",
    "tax_id": "Tax ID", "payment": "Payment method", "description": "Description", "quantity": "Quantity",
    "unit": "Unit", "unit_price": "Unit price", "units": "units", "total": "Total", "currency": "Currency",
    "rate": "Exchange rate", "same_currency": "Paid in the same foreign currency: Yes", "notes": "Notes",
    "cae": "CAE No.", "cae_due": "CAE due date", "authorized": "Authorized invoice",
}


@dataclass(frozen=True)
class InvoiceDocument:
    """Everything the PDF shows. Built from the stored issuance, never from live data."""
    is_test: bool  # issued in ARCA's test environment
    invoice_type: str  # "E" | "C"
    point_of_sale: int
    number: int
    issue_date: date
    issuer_name: str
    issuer_cuit: str
    issuer_address: str
    gross_income_id: str
    activity_start: date
    client_name: str
    client_address: str | None
    client_id_label: str  # "CUIT", "DNI", "ID impositivo"…
    client_id: str | None
    client_iva_condition: str | None  # Factura C
    client_country: str | None  # Factura E
    payment_method: str | None  # Factura E
    description: str
    service_from: date
    service_to: date
    payment_due: date
    currency: str  # "USD" | "ARS"
    total: Decimal
    rate: Decimal  # pesos per unit of `currency`; 1 for pesos
    total_ars: Decimal  # total × rate, as the invoice row stores it
    language: int | None  # Factura E: Idioma_cbte
    notes: str | None
    cae: str
    cae_due_date: date
    qr_doc_type: int | None  # tipoDocRec, when the client has an Argentine document
    qr_doc_number: int | None


def _plain(value: Decimal) -> str:
    """A JSON number with no exponent and no trailing zeros: 4500.00 -> 4500."""
    return f"{value.normalize():f}"


def qr_payload(doc: InvoiceDocument) -> str:
    """ARCA's JSON (version 1), with the numbers as numbers and nothing rounded."""
    fields = [
        ("ver", str(QR_VERSION)),
        ("fecha", json.dumps(doc.issue_date.isoformat())),
        ("cuit", str(int(doc.issuer_cuit))),
        ("ptoVta", str(doc.point_of_sale)),
        ("tipoCmp", str(INVOICE_CODES[doc.invoice_type])),
        ("nroCmp", str(doc.number)),
        ("importe", _plain(doc.total)),
        ("moneda", json.dumps(ARCA_CURRENCIES[doc.currency])),
        ("ctz", _plain(doc.rate)),
    ]
    if doc.qr_doc_type is not None and doc.qr_doc_number is not None:
        fields += [("tipoDocRec", str(doc.qr_doc_type)), ("nroDocRec", str(doc.qr_doc_number))]
    fields += [("tipoCodAut", json.dumps(CAE_AUTHORIZATION)), ("codAut", str(int(doc.cae)))]
    return "{" + ",".join(f'"{name}":{value}' for name, value in fields) + "}"


def qr_url(doc: InvoiceDocument) -> str:
    return QR_URL + "?p=" + base64.b64encode(qr_payload(doc).encode("utf-8")).decode("ascii")


def money(value: Decimal) -> str:
    """Argentine format: 1.234.567,89."""
    return f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def rate_text(value: Decimal) -> str:
    return f"{value:,.6f}".replace(",", "_").replace(".", ",").replace("_", ".")


def day(value: date) -> str:
    return value.strftime("%d/%m/%Y")


class _Page:
    """A cursor over one A4 page."""

    def __init__(self, canvas: Canvas) -> None:
        self.c = canvas

    def text(self, x: float, y: float, value: str, size: float = 9, bold: bool = False, color=black) -> None:
        self.c.setFillColor(color)
        self.c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        self.c.drawString(x, y, value)

    def right(self, x: float, y: float, value: str, size: float = 9, bold: bool = False) -> None:
        self.c.setFillColor(black)
        self.c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        self.c.drawRightString(x, y, value)

    def field(self, x: float, y: float, label: str, value: str, width: float) -> float:
        """'Label: value', wrapped to `width`; returns the y below it."""
        lines = simpleSplit(f"{label}: {value}", "Helvetica", 9, width)
        for line in lines:
            self.text(x, y, line)
            y -= LINE
        return y


def render_invoice(doc: InvoiceDocument) -> bytes:
    words = _ENGLISH if doc.invoice_type == "E" and doc.language == ENGLISH else _SPANISH
    buffer = BytesIO()
    canvas = Canvas(buffer, pagesize=A4, invariant=1, pageCompression=1)
    canvas.setTitle(f"Factura {doc.invoice_type} {doc.point_of_sale:05d}-{doc.number:08d}")
    page = _Page(canvas)
    top = PAGE_HEIGHT - MARGIN

    if doc.is_test:
        page.text(MARGIN, top, TEST_LEGEND, size=11, bold=True, color=Color(0.7, 0.1, 0.1))
        canvas.saveState()
        canvas.setFillColor(WATERMARK)
        canvas.setFont("Helvetica-Bold", 40)
        canvas.translate(PAGE_WIDTH / 2, PAGE_HEIGHT / 2)
        canvas.rotate(35)
        canvas.drawCentredString(0, 0, "SIN VALIDEZ FISCAL")
        canvas.restoreState()
        top -= 2 * LINE

    # Header: issuer on the left, letter box in the middle, invoice data on the right
    header_height = 120
    canvas.rect(MARGIN, top - header_height, CONTENT_WIDTH, header_height)
    middle = PAGE_WIDTH / 2
    canvas.line(middle, top - header_height, middle, top - 44)
    canvas.rect(middle - 22, top - 44, 44, 44)
    page.text(middle - 9, top - 28, doc.invoice_type, size=24, bold=True)
    page.text(middle - 17, top - 40, f"{words['code']} {INVOICE_CODES[doc.invoice_type]:03d}", size=7)

    left_width = middle - MARGIN - 34
    page.text(MARGIN + 8, top - 22, doc.issuer_name, size=13, bold=True)
    y = page.field(MARGIN + 8, top - 44, words["name"], doc.issuer_name, left_width)
    y = page.field(MARGIN + 8, y, words["address"], doc.issuer_address, left_width)
    page.field(MARGIN + 8, y, words["iva"], ISSUER_IVA_CONDITION, left_width)

    x = middle + 30
    page.text(x, top - 22, words["invoice"], size=15, bold=True)
    y = top - 42
    for label, value in (
        (words["point_of_sale"], f"{doc.point_of_sale:05d}"),
        (words["number"], f"{doc.number:08d}"),
        (words["issue_date"], day(doc.issue_date)),
        (words["cuit"], doc.issuer_cuit),
        (words["gross_income"], doc.gross_income_id),
        (words["activity_start"], day(doc.activity_start)),
    ):
        page.text(x, y, f"{label}: {value}")
        y -= LINE

    # Service period and payment due date
    y = top - header_height - 18
    page.text(
        MARGIN, y,
        f"{words['period_from']}: {day(doc.service_from)}   {words['period_to']}: {day(doc.service_to)}   "
        f"{words['payment_due']}: {day(doc.payment_due)}",
    )

    # Client
    y -= 10
    client_top = y
    y -= LINE + 2
    rows = []
    if doc.client_id:
        rows.append((doc.client_id_label, doc.client_id))
    rows.append((words["client"], doc.client_name))
    if doc.client_iva_condition:
        rows.append((words["iva"], doc.client_iva_condition))
    if doc.client_address:
        rows.append((words["client_address"], doc.client_address))
    if doc.client_country:
        rows.append((words["country"], doc.client_country))
    if doc.payment_method:
        rows.append((words["payment"], doc.payment_method))
    for label, value in rows:
        y = page.field(MARGIN + 8, y, label, value, CONTENT_WIDTH - 16)
    canvas.rect(MARGIN, y + 4, CONTENT_WIDTH, client_top - y - 4)

    # The item
    y -= 22
    columns = (
        (MARGIN + 4, words["description"]), (MARGIN + 300, words["quantity"]), (MARGIN + 356, words["unit"]),
        (MARGIN + 420, words["unit_price"]), (MARGIN + 480, words["subtotal"]),
    )
    canvas.setFillColor(Color(0.92, 0.92, 0.92))
    canvas.rect(MARGIN, y - 4, CONTENT_WIDTH, LINE + 4, stroke=0, fill=1)
    for column_x, label in columns:
        page.text(column_x, y, label, size=8, bold=True)
    y -= LINE + 4
    description_lines = simpleSplit(doc.description, "Helvetica", 9, 290)
    page.text(MARGIN + 300, y, "1,00")
    page.text(MARGIN + 356, y, words["units"])
    page.right(MARGIN + 470, y, money(doc.total))
    page.right(PAGE_WIDTH - MARGIN - 4, y, money(doc.total))
    for line in description_lines:
        page.text(MARGIN + 4, y, line)
        y -= LINE

    # Totals
    y -= 16
    symbol = "USD" if doc.currency == "USD" else "$"
    page.right(PAGE_WIDTH - MARGIN - 4, y, f"{words['subtotal']}: {symbol} {money(doc.total)}")
    y -= LINE + 2
    page.right(PAGE_WIDTH - MARGIN - 4, y, f"{words['total']}: {symbol} {money(doc.total)}", size=11, bold=True)
    if doc.currency != "ARS":
        y -= LINE + 6
        page.text(MARGIN, y, f"{words['currency']}: USD – Dólar estadounidense   {words['rate']}: {rate_text(doc.rate)}")
        y -= LINE
        page.text(MARGIN, y, words["same_currency"])
        y -= LINE
        for line in simpleSplit(
            "El total de este comprobante expresado en moneda de curso legal – Pesos argentinos – considerándose "
            f"un tipo de cambio consignado de {rate_text(doc.rate)} asciende a: $ {money(doc.total_ars)}",
            "Helvetica", 9, CONTENT_WIDTH,
        ):
            page.text(MARGIN, y, line)
            y -= LINE
    if doc.notes:
        y -= 6
        y = page.field(MARGIN, y, words["notes"], doc.notes, CONTENT_WIDTH)

    # Footer: the QR, the CAE and its due date
    footer = MARGIN + QR_SIZE
    widget = QrCodeWidget(qr_url(doc))
    x0, y0, x1, y1 = widget.getBounds()
    drawing = Drawing(QR_SIZE, QR_SIZE, transform=[QR_SIZE / (x1 - x0), 0, 0, QR_SIZE / (y1 - y0), 0, 0])
    drawing.add(widget)
    renderPDF.draw(drawing, canvas, MARGIN, MARGIN)
    page.right(PAGE_WIDTH - MARGIN, footer - 20, f"{words['cae']}: {doc.cae}", size=10, bold=True)
    page.right(PAGE_WIDTH - MARGIN, footer - 36, f"{words['cae_due']}: {day(doc.cae_due_date)}")
    page.text(MARGIN + QR_SIZE + 12, footer - 20, words["authorized"], size=10, bold=True)
    page.text(MARGIN + QR_SIZE + 12, footer - 36, "ARCA", color=GREY)

    canvas.showPage()
    canvas.save()
    return buffer.getvalue()
