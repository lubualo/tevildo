"""
ARCA's code lists that invoices refer to: countries, languages, document
types and the client's IVA condition.

Kept in the repository (codes.json, read from homologación on 2026-12-20, see
its `_source`) instead of asked for on every request, like the WSDLs: they
change rarely, and a template must be checkable without calling ARCA.
"""
import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

CODES_FILE = Path(__file__).resolve().parent / "codes.json"

ARGENTINA = 200  # a destination code; an export can't go there
# Document types a Factura C client is identified with. 99 ("Doc. (Otro)")
# with number 0 is how ARCA identifies a consumidor final without a document.
CUIT, CUIL, DNI, NO_DOCUMENT = 80, 86, 96, 99
C_DOC_TYPES = (CUIT, CUIL, DNI, NO_DOCUMENT)
CONSUMIDOR_FINAL = 5  # IVA condition


@dataclass(frozen=True)
class Code:
    id: int
    name: str


@dataclass(frozen=True)
class Codes:
    countries: tuple[Code, ...]  # Factura E destination (Dst_cmp)
    languages: tuple[Code, ...]  # Factura E language (Idioma_cbte)
    doc_types: tuple[Code, ...]  # Factura C client document (DocTipo), the ones Tevildo offers
    iva_conditions: tuple[Code, ...]  # Factura C client IVA condition (CondicionIVAReceptorId)

    @staticmethod
    def ids(codes: tuple[Code, ...]) -> frozenset[int]:
        return frozenset(code.id for code in codes)


def _codes(entries: list[dict]) -> tuple[Code, ...]:
    return tuple(Code(entry["id"], entry["name"]) for entry in entries)


@cache
def arca_codes() -> Codes:
    data = json.loads(CODES_FILE.read_text(encoding="utf-8"))
    return Codes(
        countries=tuple(code for code in _codes(data["countries"]) if code.id != ARGENTINA),
        languages=_codes(data["languages"]),
        doc_types=tuple(code for code in _codes(data["doc_types"]) if code.id in C_DOC_TYPES),
        iva_conditions=_codes(data["iva_conditions_c"]),
    )
