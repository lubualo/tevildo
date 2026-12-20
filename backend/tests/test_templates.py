"""Invoice templates: the E/C field rules, and the API (create, edit, archive)."""
import io
import json
import zipfile
from dataclasses import replace
from decimal import Decimal

import pytest

from app.services.arca.codes import ARGENTINA, arca_codes
from app.services.templates import TemplateError, TemplateValues, check_template

USA, ENGLISH = 212, 2
CUIT, DNI, NO_DOCUMENT = 80, 96, 99
RESPONSABLE_INSCRIPTO, CONSUMIDOR_FINAL = 1, 5
VALID_CUIT = "20-12345678-6"  # made up, with a valid check digit

E_BODY = {
    "name": "Acme mensual",
    "invoice_type": "E",
    "point_of_sale": 4,
    "client_name": "Acme Inc.",
    "client_address": "1 Main St, Springfield, USA",
    "client_country": USA,
    "client_tax_id": "12-3456789",
    "language": ENGLISH,
    "description": "Software development services",
    "amount": "4500.00",
    "payment_days": 10,
    "service_period": "previous_month",
}
C_BODY = {
    "name": "Estudio local",
    "invoice_type": "C",
    "point_of_sale": 3,
    "client_name": "Estudio Pérez SRL",
    "client_address": None,
    "doc_type": CUIT,
    "doc_number": VALID_CUIT,
    "iva_condition": RESPONSABLE_INSCRIPTO,
    "description": "Consultoría",
    "payment_days": 0,
    "service_period": "current_month",
}


def _values(body: dict, **changes) -> TemplateValues:
    fields = {name: None for name in TemplateValues.__dataclass_fields__}
    fields.update(body)
    fields["amount"] = Decimal(fields["amount"]) if fields["amount"] else None
    return replace(TemplateValues(**fields), **changes)


# --- Codes ------------------------------------------------------------------

def test_codes_come_from_the_repository_without_argentina_as_a_destination():
    codes = arca_codes()
    ids = {code.id for code in codes.countries}
    assert USA in ids and ARGENTINA not in ids
    assert [code.id for code in codes.languages] == [1, 2, 3]
    assert {code.id for code in codes.doc_types} == {80, 86, 96, 99}
    assert CONSUMIDOR_FINAL in {code.id for code in codes.iva_conditions}


# --- Rules ------------------------------------------------------------------

def test_valid_templates_pass_and_take_their_currency():
    e = check_template(_values(E_BODY))
    c = check_template(_values(C_BODY))
    assert (e.currency, c.currency) == ("USD", "ARS")
    assert c.doc_number == "20123456786"  # separators dropped


@pytest.mark.parametrize(("changes", "message"), [
    ({"client_address": None}, "domicilio"),
    ({"client_country": ARGENTINA}, "país"),
    ({"client_country": 9999}, "país"),
    ({"client_tax_id": "  "}, "identificación fiscal"),
    ({"language": 7}, "idioma"),
    ({"doc_type": CUIT}, "datos de factura C"),
])
def test_factura_e_rules(changes, message):
    with pytest.raises(TemplateError, match=message):
        check_template(_values(E_BODY, **changes))


@pytest.mark.parametrize(("changes", "message"), [
    ({"doc_type": 94}, "tipo de documento"),  # pasaporte: not offered
    ({"iva_condition": 2}, "condición frente al IVA"),
    ({"doc_number": "20-12345678-7"}, "CUIT/CUIL no es válido"),
    ({"doc_type": DNI, "doc_number": "123"}, "DNI"),
    ({"doc_type": NO_DOCUMENT, "doc_number": "123", "iva_condition": CONSUMIDOR_FINAL}, "no lleva número"),
    ({"doc_type": NO_DOCUMENT, "doc_number": None}, "consumidor final"),
    ({"language": ENGLISH}, "datos de factura E"),
])
def test_factura_c_rules(changes, message):
    with pytest.raises(TemplateError, match=message):
        check_template(_values(C_BODY, **changes))


def test_consumidor_final_without_document():
    values = check_template(_values(C_BODY, doc_type=NO_DOCUMENT, doc_number=None, iva_condition=CONSUMIDOR_FINAL))
    assert values.doc_number is None
    assert check_template(_values(C_BODY, doc_type=DNI, doc_number="12.345.678")).doc_number == "12345678"


# --- API --------------------------------------------------------------------

def _create(client, body: dict) -> dict:
    resp = client.post("/api/templates", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_create_list_and_read(client):
    e = _create(client, E_BODY)
    c = _create(client, C_BODY)
    assert (e["currency"], e["amount"], e["doc_type"]) == ("USD", "4500.00", None)
    assert (c["currency"], c["amount"], c["doc_number"]) == ("ARS", None, "20123456786")
    assert [t["name"] for t in client.get("/api/templates").json()] == ["Acme mensual", "Estudio local"]
    assert client.get(f"/api/templates/{e['id']}").json() == e
    assert client.get("/api/templates/nope").status_code == 404


def test_rules_and_bounds_are_enforced(client):
    resp = client.post("/api/templates", json=E_BODY | {"client_country": None})
    assert resp.status_code == 422 and resp.json()["detail"] == "Elegí el país del cliente."
    for bad in ({"point_of_sale": 0}, {"point_of_sale": 99999}, {"amount": "0"}, {"amount": "1.234"},
                {"payment_days": 366}, {"service_period": "next_month"}, {"invoice_type": "A"}, {"unknown": 1},
                {"name": "  "}):
        assert client.post("/api/templates", json=E_BODY | bad).status_code == 422, bad


def test_names_are_unique_among_active_templates(client):
    first = _create(client, E_BODY)
    resp = client.post("/api/templates", json=C_BODY | {"name": "Acme mensual"})
    assert resp.status_code == 409 and resp.json()["detail"] == "Ya hay una plantilla con ese nombre."
    client.post(f"/api/templates/{first['id']}/archive")
    assert _create(client, C_BODY | {"name": "Acme mensual"})["invoice_type"] == "C"


def test_edit_replaces_every_field(client):
    template = _create(client, E_BODY)
    resp = client.put(f"/api/templates/{template['id']}", json=C_BODY | {"name": "Ahora C"})
    assert resp.status_code == 200, resp.text
    edited = resp.json()
    assert (edited["invoice_type"], edited["currency"], edited["client_country"], edited["language"]) == ("C", "ARS", None, None)
    assert edited["created_at"] == template["created_at"]


def test_archive_hides_and_freezes(client):
    template = _create(client, E_BODY)
    archived = client.post(f"/api/templates/{template['id']}/archive").json()
    assert archived["archived_at"] is not None
    # Idempotent: the first date stays
    assert client.post(f"/api/templates/{template['id']}/archive").json()["archived_at"] == archived["archived_at"]
    assert client.get("/api/templates").json() == []
    assert [t["id"] for t in client.get("/api/templates?include_archived=true").json()] == [template["id"]]
    resp = client.put(f"/api/templates/{template['id']}", json=E_BODY)
    assert resp.status_code == 409 and resp.json()["detail"] == "La plantilla está archivada."


def test_codes_endpoint(client):
    codes = client.get("/api/templates/codes").json()
    assert {"id": USA, "name": "ESTADOS UNIDOS"} in codes["countries"]
    assert set(codes) == {"countries", "languages", "doc_types", "iva_conditions"}


def test_templates_are_in_the_backup(client):
    _create(client, E_BODY)
    resp = client.get("/api/reports/backup")
    assert resp.status_code == 200, resp.text
    with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
        templates = json.loads(archive.read("data/templates.json"))
    assert [(t["name"], t["amount"]) for t in templates] == [("Acme mensual", "4500.00")]
