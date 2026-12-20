"""
Invoice template rules: which client fields each invoice type needs.

A Factura E (export) client is identified by country, tax ID abroad and
address, and the invoice has a language. A Factura C (domestic) client is
identified by an Argentine document and an IVA condition. Each type takes only
its own fields, so a template can't carry data that would never be sent.
Messages are in Spanish: they are shown as they are.
"""
import re
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from app.services.arca.codes import CONSUMIDOR_FINAL, CUIL, CUIT, DNI, NO_DOCUMENT, Codes, arca_codes
from app.services.arca.credentials import CredentialsError, normalize_cuit

InvoiceType = Literal["E", "C"]
ServicePeriod = Literal["previous_month", "current_month"]

CURRENCY = {"E": "USD", "C": "ARS"}  # Factura C in pesos only, for now
E_FIELDS = ("client_country", "client_tax_id", "language")
C_FIELDS = ("doc_type", "doc_number", "iva_condition")
_DNI = re.compile(r"[0-9]{7,8}")
_SEPARATORS = re.compile(r"[\s.-]")


class TemplateError(ValueError):
    """The template can't be saved as it is. The message is for the user."""


@dataclass(frozen=True)
class TemplateValues:
    name: str
    invoice_type: InvoiceType
    point_of_sale: int
    client_name: str
    client_address: str | None
    client_country: int | None
    client_tax_id: str | None
    language: int | None
    doc_type: int | None
    doc_number: str | None
    iva_condition: int | None
    description: str
    amount: Decimal | None
    payment_days: int
    service_period: ServicePeriod

    @property
    def currency(self) -> str:
        return CURRENCY[self.invoice_type]


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _check_e(values: TemplateValues, codes: Codes) -> TemplateValues:
    if _blank(values.client_address):
        raise TemplateError("La factura E necesita el domicilio del cliente.")
    if values.client_country not in Codes.ids(codes.countries):
        raise TemplateError("Elegí el país del cliente.")
    if _blank(values.client_tax_id):
        raise TemplateError("La factura E necesita la identificación fiscal del cliente en su país.")
    if values.language not in Codes.ids(codes.languages):
        raise TemplateError("Elegí el idioma de la factura.")
    return values


def _doc_number(doc_type: int, number: str | None) -> str | None:
    digits = _SEPARATORS.sub("", number or "")
    if doc_type == NO_DOCUMENT:
        if digits:
            raise TemplateError("Sin documento no lleva número.")
        return None
    if doc_type in (CUIT, CUIL):
        try:
            return normalize_cuit(digits)
        except CredentialsError:
            raise TemplateError("El CUIT/CUIL no es válido: revisá los 11 dígitos.") from None
    if doc_type == DNI and _DNI.fullmatch(digits):
        return digits
    raise TemplateError("El DNI tiene que tener 7 u 8 dígitos.")


def _check_c(values: TemplateValues, codes: Codes) -> TemplateValues:
    if values.doc_type not in Codes.ids(codes.doc_types):
        raise TemplateError("Elegí el tipo de documento del cliente.")
    if values.iva_condition not in Codes.ids(codes.iva_conditions):
        raise TemplateError("Elegí la condición frente al IVA del cliente.")
    if values.doc_type == NO_DOCUMENT and values.iva_condition != CONSUMIDOR_FINAL:
        raise TemplateError("Un cliente sin documento solo puede ser consumidor final.")
    return replace(values, doc_number=_doc_number(values.doc_type, values.doc_number))


def check_template(values: TemplateValues, codes: Codes | None = None) -> TemplateValues:
    """The values ready to save (document number normalized), or TemplateError."""
    codes = codes or arca_codes()
    other_type, other = ("C", C_FIELDS) if values.invoice_type == "E" else ("E", E_FIELDS)
    if any(not _blank(getattr(values, name)) for name in other):
        raise TemplateError(f"Hay datos de factura {other_type} en una plantilla de factura {values.invoice_type}.")
    values = replace(values, **{name: None for name in other})
    return _check_e(values, codes) if values.invoice_type == "E" else _check_c(values, codes)
