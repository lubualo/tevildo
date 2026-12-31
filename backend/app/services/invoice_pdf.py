"""
The PDF of an invoice or a credit note Tevildo issued through ARCA: what ARCA's
own shows, in the same places (letter box with the type code, issuer, client,
item, totals, CAE and QR), set as grey labels over their values with rules
between the blocks. A credit note also names the invoice it cancels.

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
from pathlib import Path

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import Color
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from app.models.invoice import CREDIT_NOTE, INVOICE

QR_URL = "https://www.arca.gob.ar/fe/qr/"
QR_VERSION = 1
CAE_AUTHORIZATION = "E"  # tipoCodAut: "E" for a CAE, "A" for a CAEA
# ARCA's tipo de comprobante, by invoice type and kind of document
VOUCHER_CODES = {("E", INVOICE): 19, ("C", INVOICE): 11, ("E", CREDIT_NOTE): 21, ("C", CREDIT_NOTE): 13}
ARCA_CURRENCIES = {"USD": "DOL", "ARS": "PES"}
ENGLISH = 2  # Idioma_cbte
TEST_LEGEND = "COMPROBANTE DE PRUEBA – SIN VALIDEZ FISCAL"
ISSUER_IVA_CONDITION = "Responsable Monotributo"

# IBM Plex Sans (SIL Open Font License, fonts/LICENSE.txt), embedded as subsets:
# the typeface of the app. reportlab subsets it the same way every time, so the
# PDF stays deterministic.
_FONT_DIR = Path(__file__).parent / "fonts"
REGULAR, SEMIBOLD = "IBMPlexSans", "IBMPlexSans-SemiBold"
pdfmetrics.registerFont(TTFont(REGULAR, str(_FONT_DIR / "IBMPlexSans-Regular.ttf")))
pdfmetrics.registerFont(TTFont(SEMIBOLD, str(_FONT_DIR / "IBMPlexSans-SemiBold.ttf")))

# Layout, in points
PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 42
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
LABEL_SIZE, TEXT_SIZE = 9, 10
LEADING = 1.3  # line height of wrapped text, per point of size
LABEL_GAP = 3  # between a label and the value under it
PAIR_STEP = 18  # from the baseline of a value to the next label under it
ROW_STEP = 14  # between rows of "label  value"
COLUMN_GAP = 12  # between the label column and its values
RULE, HAIRLINE = 1.1, 0.6  # line widths: the main divisions, the lighter ones
TEST_BAND = 18
LETTER_BOX = 46
CLIENT_SPLIT = 300  # where the second column of the client block starts
DESCRIPTION_WIDTH = 260
TOTALS_WIDTH = 200
QR_SIZE = 96
FOOTER_TOP = MARGIN + QR_SIZE + 12  # the rule above ARCA's authorization
FOOTER_GAP = 6  # what the last line of the totals keeps from it

INK = Color(0.07, 0.07, 0.07)
GREY = Color(0.37, 0.37, 0.37)
RULE_GREY = Color(0.6, 0.6, 0.6)
RED = Color(0.7, 0.1, 0.1)
WATERMARK = Color(0.8, 0.1, 0.1, alpha=0.1)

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
    "credit_note": "NOTA DE CRÉDITO", "cancels": "Comprobante que anula", "cancelled": "Factura {type} {number} del {date}",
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
    "credit_note": "CREDIT NOTE", "cancels": "Cancels", "cancelled": "Invoice {type} {number} dated {date}",
}
# Spanish names both documents "comprobante"; English has to say which one it is
_ENGLISH_CREDIT_NOTE = {**_ENGLISH, "number": "Credit note No.", "authorized": "Authorized credit note"}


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
    payment_due: date | None  # None: a credit note E has no payment date (WSFEXv1 1673)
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
    # The three below have defaults: invoices stored before credit notes existed lack them
    document_kind: str = INVOICE  # "invoice" | "credit_note"
    cancels_number: str | None = None  # credit note: the invoice it cancels, "00004-00000001"
    cancels_date: date | None = None

    @property
    def voucher_code(self) -> int:
        return VOUCHER_CODES[(self.invoice_type, self.document_kind)]

    @property
    def is_credit_note(self) -> bool:
        return self.document_kind == CREDIT_NOTE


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
        ("tipoCmp", str(doc.voucher_code)),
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
    """Drawing helpers over one A4 page. Every y is a text baseline."""

    def __init__(self, canvas: Canvas) -> None:
        self.c = canvas

    def text(self, x: float, y: float, value: str, size: float = TEXT_SIZE, font: str = REGULAR, color=INK) -> None:
        self.c.setFillColor(color)
        self.c.setFont(font, size)
        self.c.drawString(x, y, value)

    def right(self, x: float, y: float, value: str, size: float = TEXT_SIZE, font: str = REGULAR, color=INK) -> None:
        self.c.setFillColor(color)
        self.c.setFont(font, size)
        self.c.drawRightString(x, y, value)

    def rule(self, x0: float, x1: float, y: float, width: float = HAIRLINE, color=RULE_GREY) -> None:
        self.c.setStrokeColor(color)
        self.c.setLineWidth(width)
        self.c.line(x0, y, x1, y)

    def lines(
        self, x: float, y: float, value: str, width: float, size: float = TEXT_SIZE, font: str = REGULAR, color=INK,
    ) -> float:
        """`value` wrapped to `width`; returns the last baseline used."""
        leading = size * LEADING
        for index, line in enumerate(simpleSplit(value, font, size, width) or [""]):
            self.text(x, y - index * leading, line, size, font, color)
        return y - index * leading

    def pair(
        self, x: float, y: float, label: str, value: str, width: float, size: float = TEXT_SIZE, font: str = REGULAR,
    ) -> float:
        """A grey label with its value under it; returns the value's last baseline."""
        self.text(x, y, label, LABEL_SIZE, color=GREY)
        return self.lines(x, y - size - LABEL_GAP, value, width, size, font)

    def rows(self, x: float, y: float, rows: list[tuple[str, str]], width: float) -> float:
        """Grey labels in a column with their values beside them; returns the last baseline used."""
        value_x = x + max(stringWidth(label, REGULAR, TEXT_SIZE) for label, _ in rows) + COLUMN_GAP
        for label, value in rows:
            self.text(x, y, label, color=GREY)
            y = self.lines(value_x, y, value, x + width - value_x) - ROW_STEP
        return y + ROW_STEP


def _test_marks(canvas: Canvas, page: _Page, top: float) -> float:
    """The legend band and the diagonal watermark of a test invoice; returns the top below the band."""
    canvas.setStrokeColor(RED)
    canvas.setLineWidth(HAIRLINE)
    canvas.rect(MARGIN, top - TEST_BAND, CONTENT_WIDTH, TEST_BAND)
    canvas.setFillColor(RED)
    canvas.setFont(SEMIBOLD, LABEL_SIZE)
    canvas.drawCentredString(PAGE_WIDTH / 2, top - TEST_BAND + 5.5, TEST_LEGEND)
    canvas.saveState()
    canvas.setFillColor(WATERMARK)
    canvas.setFont(SEMIBOLD, 40)
    canvas.translate(PAGE_WIDTH / 2, PAGE_HEIGHT / 2)
    canvas.rotate(35)
    canvas.drawCentredString(0, 0, "SIN VALIDEZ FISCAL")
    canvas.restoreState()
    return top - TEST_BAND - 18


def _header(canvas: Canvas, page: _Page, doc: InvoiceDocument, words: dict[str, str], top: float) -> float:
    """Issuer on the left, the letter box in the middle, the invoice's data on the right; returns the rule below."""
    middle = PAGE_WIDTH / 2
    side_width = middle - LETTER_BOX / 2 - 20 - MARGIN

    y = top - LABEL_SIZE
    page.text(MARGIN, y, words["name"], LABEL_SIZE, color=GREY)
    y = page.lines(MARGIN, y - 18, doc.issuer_name, side_width, 16, SEMIBOLD)
    y = page.pair(MARGIN, y - PAIR_STEP, words["address"], doc.issuer_address, side_width)
    left_bottom = page.pair(MARGIN, y - PAIR_STEP, words["iva"], ISSUER_IVA_CONDITION, side_width)

    x = middle + LETTER_BOX / 2 + 20
    page.text(x, top - 13, words["credit_note" if doc.is_credit_note else "invoice"], 16, SEMIBOLD)
    y = top - 33
    point_of_sale, number = f"{doc.point_of_sale:05d}", f"{doc.number:08d}"
    page.pair(x, y, words["point_of_sale"], point_of_sale, side_width, 12, SEMIBOLD)
    number_x = x + stringWidth(words["point_of_sale"], REGULAR, LABEL_SIZE) + 24
    page.pair(number_x, y, words["number"], number, side_width, 12, SEMIBOLD)
    right_bottom = page.rows(x, y - 36, [
        (words["issue_date"], day(doc.issue_date)),
        (words["cuit"], doc.issuer_cuit),
        (words["gross_income"], doc.gross_income_id),
        (words["activity_start"], day(doc.activity_start)),
    ], side_width)

    bottom = min(left_bottom, right_bottom) - 13
    canvas.setStrokeColor(INK)
    canvas.setLineWidth(RULE)
    canvas.rect(middle - LETTER_BOX / 2, top - LETTER_BOX, LETTER_BOX, LETTER_BOX)
    canvas.line(middle, top - LETTER_BOX, middle, bottom)
    canvas.setFillColor(INK)
    canvas.setFont(SEMIBOLD, 26)
    canvas.drawCentredString(middle, top - 27, doc.invoice_type)
    canvas.setFont(REGULAR, 8)
    canvas.drawCentredString(middle, top - 40, f"{words['code']} {doc.voucher_code:03d}")
    page.rule(MARGIN, PAGE_WIDTH - MARGIN, bottom, RULE, INK)
    return bottom


def _period(page: _Page, doc: InvoiceDocument, words: dict[str, str], top: float) -> float:
    """
    Service period and payment due date, side by side; returns the rule below.
    A credit note says first which invoice it cancels.
    """
    x, y = MARGIN, top - 17
    if doc.cancels_number and doc.cancels_date:
        cancelled = words["cancelled"].format(
            type=doc.invoice_type, number=doc.cancels_number, date=day(doc.cancels_date),
        )
        y = page.pair(x, y, words["cancels"], cancelled, CONTENT_WIDTH, font=SEMIBOLD) - PAIR_STEP
    pairs = [(words["period_from"], day(doc.service_from)), (words["period_to"], day(doc.service_to))]
    if doc.payment_due:
        pairs.append((words["payment_due"], day(doc.payment_due)))
    for label, value in pairs:
        page.pair(x, y, label, value, CONTENT_WIDTH)
        x += max(stringWidth(label, REGULAR, LABEL_SIZE), stringWidth(value, REGULAR, TEXT_SIZE)) + 32
    bottom = y - TEXT_SIZE - LABEL_GAP - 11
    page.rule(MARGIN, PAGE_WIDTH - MARGIN, bottom)
    return bottom


def _client(page: _Page, doc: InvoiceDocument, words: dict[str, str], top: float) -> float:
    """Who the invoice is for; returns the rule below."""
    y = top - 17
    left_width = CLIENT_SPLIT - 24
    left_bottom = page.pair(MARGIN, y, words["client"], doc.client_name, left_width, 13, SEMIBOLD)
    if doc.client_address:
        left_bottom = page.pair(
            MARGIN, left_bottom - PAIR_STEP, words["client_address"], doc.client_address, left_width,
        )
    rows = [
        (label, value) for label, value in (
            (doc.client_id_label, doc.client_id),
            (words["iva"], doc.client_iva_condition),
            (words["country"], doc.client_country),
            (words["payment"], doc.payment_method),
        ) if value
    ]
    right_bottom = page.rows(MARGIN + CLIENT_SPLIT, y, rows, CONTENT_WIDTH - CLIENT_SPLIT) if rows else y
    bottom = min(left_bottom, right_bottom) - 13
    page.rule(MARGIN, PAGE_WIDTH - MARGIN, bottom)
    return bottom


def _item(page: _Page, doc: InvoiceDocument, words: dict[str, str], top: float) -> float:
    """The one line of the invoice; returns the rule below."""
    right_edge = PAGE_WIDTH - MARGIN
    quantity_x, unit_x, price_x = MARGIN + 310, MARGIN + 372, MARGIN + 440
    y = top - 24
    page.text(MARGIN, y, words["description"], LABEL_SIZE, color=GREY)
    for x, label in (
        (quantity_x, words["quantity"]), (unit_x, words["unit"]), (price_x, words["unit_price"]),
        (right_edge, words["subtotal"]),
    ):
        page.right(x, y, label, LABEL_SIZE, color=GREY)
    page.rule(MARGIN, right_edge, y - 6, RULE, INK)

    y -= 21
    page.right(quantity_x, y, "1,00")
    page.right(unit_x, y, words["units"])
    page.right(price_x, y, money(doc.total))
    page.right(right_edge, y, money(doc.total))
    bottom = page.lines(MARGIN, y, doc.description, DESCRIPTION_WIDTH) - 9
    page.rule(MARGIN, right_edge, bottom)
    return bottom


def _totals(page: _Page, doc: InvoiceDocument, words: dict[str, str], top: float) -> float:
    """The total on the right; for a foreign currency, its rate and the amount in pesos on the left."""
    right_edge = PAGE_WIDTH - MARGIN
    x = right_edge - TOTALS_WIDTH
    symbol = "USD" if doc.currency == "USD" else "$"
    y = top - 19
    page.text(x, y, words["subtotal"], color=GREY)
    page.right(right_edge, y, f"{symbol} {money(doc.total)}")
    page.rule(x, right_edge, y - 8, RULE, INK)
    page.text(x, y - 27, words["total"], font=SEMIBOLD)
    page.right(right_edge, y - 27, f"{symbol} {money(doc.total)}", 16, SEMIBOLD)
    bottom = y - 27
    if doc.currency != "ARS":
        width = x - MARGIN - 28
        left = page.rows(MARGIN, y, [
            (words["currency"], "USD – Dólar estadounidense"), (words["rate"], rate_text(doc.rate)),
        ], width)
        if not doc.is_credit_note:  # a credit note doesn't declare it (WSFEXv1 1605)
            left = page.lines(MARGIN, left - 17, words["same_currency"], width) - 16
        else:
            left -= 17
        left = page.lines(
            MARGIN, left,
            "El total de este comprobante expresado en moneda de curso legal – Pesos argentinos – considerándose "
            f"un tipo de cambio consignado de {rate_text(doc.rate)} asciende a: $ {money(doc.total_ars)}",
            width, LABEL_SIZE, color=GREY,
        )
        bottom = min(bottom, left)
    if doc.notes:
        bottom = page.pair(MARGIN, bottom - 26, words["notes"], doc.notes, CONTENT_WIDTH)
    return bottom


def _footer(canvas: Canvas, page: _Page, doc: InvoiceDocument, words: dict[str, str]) -> None:
    """ARCA's authorization, at the foot of the page: the QR, the CAE and its due date."""
    right_edge = PAGE_WIDTH - MARGIN
    page.rule(MARGIN, right_edge, FOOTER_TOP, RULE, INK)
    widget = QrCodeWidget(qr_url(doc))
    x0, y0, x1, y1 = widget.getBounds()
    drawing = Drawing(QR_SIZE, QR_SIZE, transform=[QR_SIZE / (x1 - x0), 0, 0, QR_SIZE / (y1 - y0), 0, 0])
    drawing.add(widget)
    renderPDF.draw(drawing, canvas, MARGIN, MARGIN)

    x = MARGIN + QR_SIZE + 14
    page.text(x, MARGIN + 54, words["authorized"], 11, SEMIBOLD)
    page.text(x, MARGIN + 40, "ARCA", color=GREY)
    page.right(right_edge, MARGIN + 76, words["cae"], LABEL_SIZE, color=GREY)
    page.right(right_edge, MARGIN + 60, doc.cae, 13, SEMIBOLD)
    page.right(right_edge, MARGIN + 38, words["cae_due"], LABEL_SIZE, color=GREY)
    page.right(right_edge, MARGIN + 25, day(doc.cae_due_date))


def _fits_one_page(doc: InvoiceDocument, words: dict[str, str], top: float) -> bool:
    """Whether the totals drawn from `top` end above ARCA's authorization, tried on a scratch page."""
    return _totals(_Page(Canvas(BytesIO(), pagesize=A4)), doc, words, top) >= FOOTER_TOP + FOOTER_GAP


def render_invoice(doc: InvoiceDocument) -> bytes:
    english = doc.invoice_type == "E" and doc.language == ENGLISH
    words = (_ENGLISH_CREDIT_NOTE if doc.is_credit_note else _ENGLISH) if english else _SPANISH
    buffer = BytesIO()
    canvas = Canvas(buffer, pagesize=A4, invariant=1, pageCompression=1)
    title = "Nota de crédito" if doc.is_credit_note else "Factura"
    canvas.setTitle(f"{title} {doc.invoice_type} {doc.point_of_sale:05d}-{doc.number:08d}")
    page = _Page(canvas)

    def start_page() -> float:
        """The test marks and the heading, on every page; returns where the content starts."""
        top = PAGE_HEIGHT - MARGIN
        if doc.is_test:
            top = _test_marks(canvas, page, top)
        return _header(canvas, page, doc, words, top)

    top = _period(page, doc, words, start_page())
    top = _client(page, doc, words, top)
    top = _item(page, doc, words, top)
    if not _fits_one_page(doc, words, top):  # a long description: totals and CAE go on a second page
        canvas.showPage()
        top = start_page()
    _totals(page, doc, words, top)
    _footer(canvas, page, doc, words)

    canvas.showPage()
    canvas.save()
    return buffer.getvalue()
