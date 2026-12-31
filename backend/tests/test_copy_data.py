"""
scripts/copy_data.py against two real Postgres databases (tevildo_test_src,
tevildo_test_dst, created next to tevildo_test) and LocalStorage directories
standing in for the local PDFs and the Blob store.
"""
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.database import Base, make_engine
from app.models import (
    ArcaAccessTicket,
    ArcaIssuance,
    ArcaRequestLog,
    FxReferenceRate,
    Invoice,
    InvoiceParseAttempt,
    InvoiceTemplate,
    MonotributoCategoryLimit,
    MonotributoCategoryVersion,
    StoredFile,
    Tag,
    UserSettings,
)
from app.services.storage import LocalStorage, sha256_hex
from app.services.windows import argentina_today, monotributo_windows
from scripts import copy_data
from scripts.copy_data import CopyError, copy_all, copy_pdfs, open_source, preflight, verify_only
from tests.conftest import TEST_DATABASE_URL, alembic_config, minimal_pdf

TODAY = argentina_today()
RECENT = (TODAY - timedelta(days=20)).isoformat()
OLD = (TODAY - timedelta(days=400)).isoformat()  # outside the exclusion window
EXCLUSION = monotributo_windows(TODAY).exclusion.label


def _url(database: str) -> str:
    return make_url(TEST_DATABASE_URL).set(database=database).render_as_string(hide_password=False)


SRC_URL, DST_URL = _url("tevildo_test_src"), _url("tevildo_test_dst")


@pytest.fixture(scope="session")
def copy_databases():
    """Create and migrate both databases once per session."""
    admin = create_engine(TEST_DATABASE_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        for name in ("tevildo_test_src", "tevildo_test_dst"):
            conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
            conn.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()
    engines = {}
    for name, url in (("src", SRC_URL), ("dst", DST_URL)):
        engine = make_engine(url)
        with engine.begin() as conn:
            cfg = alembic_config()
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
        engines[name] = engine
    yield engines
    for engine in engines.values():
        engine.dispose()


@pytest.fixture
def dbs(copy_databases):
    """Both databases emptied before each test."""
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    for engine in copy_databases.values():
        with engine.begin() as conn:
            conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    return copy_databases


@pytest.fixture
def src_storage(tmp_path):
    return LocalStorage(tmp_path / "src")


@pytest.fixture
def dst_storage(tmp_path):
    return LocalStorage(tmp_path / "dst")


def _add_invoice(session: Session, storage: LocalStorage, number: str | None, *, issue_date: str = RECENT,
                 locked: bool = True, total_ars: str = "1885875.00") -> Invoice:
    content = minimal_pdf(number or "draft")
    sf = StoredFile(id=str(uuid.uuid4()), relative_path=f"invoices/2026/11/{uuid.uuid4()}.pdf",
                    sha256=sha256_hex(content), mime_type="application/pdf", byte_size=len(content),
                    created_at=datetime(2026, 11, 30, 12, 0, 0))
    storage.put(sf.relative_path, content, sf.mime_type)
    inv = Invoice(
        id=str(uuid.uuid4()), status="PARSED", uploaded_at=datetime(2026, 11, 30, 12, 0, 0),
        locked_at=datetime(2026, 12, 1, 9, 30, 15, 123456) if locked else None,
        invoice_type="E", point_of_sale="00002", invoice_number=number, issue_date=issue_date,
        client_name="Deel Inc", currency="USD", total_original=Decimal("1175.00"),
        total_ars=Decimal(total_ars), fx_rate=Decimal("1605.0000"), fx_date=issue_date, fx_source="BNA",
        stored_file_id=sf.id,
    )
    session.add_all([sf, inv])
    return inv


@pytest.fixture
def seeded(dbs, src_storage):
    """A source with every table populated: 2 locked invoices (one outside the window), 1 unlocked."""
    with Session(dbs["src"]) as s:
        version = MonotributoCategoryVersion(id=str(uuid.uuid4()), name="2026-v1", valid_from="2026-08-01",
                                             created_at=datetime(2026, 8, 1))
        s.add(version)
        s.add(MonotributoCategoryLimit(id=str(uuid.uuid4()), version_id=version.id, category_letter="A",
                                       annual_income_limit_services=Decimal("10277988.13"),
                                       annual_income_limit_goods=Decimal("10277988.13"),
                                       created_at=datetime(2026, 8, 1)))
        s.add(UserSettings(id=str(uuid.uuid4()), company_name="Test", current_category="A",
                           income_type="services", issuer_address="Calle 1, CABA", gross_income_id="901-1",
                           created_at=datetime(2026, 8, 1), updated_at=datetime(2026, 8, 1)))
        template = InvoiceTemplate(id=str(uuid.uuid4()), name="Acme", invoice_type="E", point_of_sale=4,
                                   client_name="Acme Inc.", client_address="1 Main St", client_country=212,
                                   client_tax_id="12-3456789", language=2, currency="USD", description="Services",
                                   amount=Decimal("4500.00"), payment_days=10, service_period="previous_month",
                                   created_at=datetime(2026, 11, 1), updated_at=datetime(2026, 11, 2))
        s.add(template)
        s.flush()
        s.add(ArcaIssuance(id=str(uuid.uuid4()), environment="homologacion", invoice_type="E", point_of_sale=4,
                           number=1, request_id=1, template_id=template.id, request_json='{"arca": {}, "printed": {}}',
                           state="rejected", error_code="1500", error_message="Fecha_cbte",
                           created_at=datetime(2026, 12, 1, 10, 0), sent_at=datetime(2026, 12, 1, 10, 0, 1),
                           resolved_at=datetime(2026, 12, 1, 10, 0, 2)))
        recent = _add_invoice(s, src_storage, "00002-00000011")
        _add_invoice(s, src_storage, "00002-00000001", issue_date=OLD, total_ars="1000.50")
        _add_invoice(s, src_storage, "00002-00000012", locked=False)
        s.add(InvoiceParseAttempt(id=str(uuid.uuid4()), invoice_id=recent.id, parser_name="pdfplumber_v1",
                                  confidence=Decimal("0.95"), created_at=datetime(2026, 11, 30, 12, 0, 1)))
        tag = Tag(id=str(uuid.uuid4()), name="deel")
        recent.tags.append(tag)
        s.add(FxReferenceRate(id=str(uuid.uuid4()), kind="MEP", source="dolarapi",
                              quoted_at=datetime(2026, 11, 30, 14, 1), buy=Decimal("1664.4000"),
                              sell=Decimal("1664.4000"), fetched_at=datetime(2026, 11, 30, 14, 5)))
        s.add(ArcaRequestLog(id=str(uuid.uuid4()), environment="homologacion", service="wsfe", operation="FEDummy",
                             url="https://arca.test/wsfev1", requested_at=datetime(2026, 11, 30, 15, 0), duration_ms=120,
                             outcome="timeout"))
        s.add(ArcaAccessTicket(id=str(uuid.uuid4()), environment="homologacion", service="wsfe",
                               certificate_sha256="ab" * 32, token="t", sign="s",
                               generated_at=datetime(2026, 11, 30, 15, 0), expires_at=datetime(2026, 12, 1, 3, 0)))
        s.commit()
    return dbs


def _preflight(dbs, src_storage, dst_storage):
    with open_source(SRC_URL).connect() as source, dbs["dst"].connect() as target:
        return preflight(source, target, src_storage, dst_storage, TODAY)


def _count(engine, model) -> int:
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(model)).scalar()


# --- Pre-flight -------------------------------------------------------------

def test_preflight_reports_counts_and_totals(seeded, src_storage, dst_storage):
    report = _preflight(seeded, src_storage, dst_storage)

    assert report.ok, report.problems
    assert (report.invoices, report.locked, report.files) == (3, 2, 3)
    assert report.locked_totals["all-time"] == Decimal("1886875.50")
    assert report.locked_totals[EXCLUSION] == Decimal("1885875.00")
    assert set(report.locked_totals) == {"all-time"} | {w.label for w in monotributo_windows(TODAY).all()}
    assert report.already_in_target == 0
    assert any("00002-00000012" in n and "not locked" in n for n in report.notes)


def test_preflight_flags_incomplete_invoice(seeded, src_storage, dst_storage):
    with Session(seeded["src"]) as s:
        _add_invoice(s, src_storage, None, locked=False)
        s.commit()

    report = _preflight(seeded, src_storage, dst_storage)

    assert any("no number" in p and "missing número" in p for p in report.problems)


def test_preflight_flags_missing_and_tampered_source_pdfs(seeded, src_storage, dst_storage, tmp_path):
    with seeded["src"].connect() as conn:
        keys = conn.execute(select(StoredFile.relative_path).order_by(StoredFile.relative_path)).scalars().all()
    (tmp_path / "src" / keys[0]).unlink()
    (tmp_path / "src" / keys[1]).write_bytes(b"%PDF-tampered")

    report = _preflight(seeded, src_storage, dst_storage)

    assert any(p.startswith("source PDF missing") and keys[0] in p for p in report.problems)
    assert any("does not match its SHA-256" in p and keys[1] in p for p in report.problems)


def test_preflight_flags_non_empty_target(seeded, src_storage, dst_storage):
    with Session(seeded["dst"]) as s:
        s.add(UserSettings(id=str(uuid.uuid4()), income_type="services",
                           created_at=datetime(2026, 12, 1), updated_at=datetime(2026, 12, 1)))
        s.commit()

    report = _preflight(seeded, src_storage, dst_storage)

    assert "target table user_settings is not empty (1 rows)" in report.problems


def test_preflight_refuses_revision_mismatch(seeded, src_storage, dst_storage):
    with seeded["dst"].begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = 'other'"))
    try:
        with pytest.raises(CopyError, match="revision mismatch"):
            _preflight(seeded, src_storage, dst_storage)
    finally:
        with seeded["dst"].begin() as conn:
            conn.execute(text("DELETE FROM alembic_version"))
        with seeded["dst"].begin() as conn:
            cfg = alembic_config()
            cfg.attributes["connection"] = conn
            command.stamp(cfg, "head")


# --- Copy -------------------------------------------------------------------

def test_copy_is_exact_and_verifiable(seeded, src_storage, dst_storage, tmp_path):
    pdfs, counts = copy_all(open_source(SRC_URL), seeded["dst"], src_storage, dst_storage, TODAY)

    assert (pdfs.uploaded, pdfs.already_present) == (3, 0)
    assert counts["invoice"] == 3 and counts["invoice_tag"] == 1 and counts["user_settings"] == 1
    with seeded["src"].connect() as s, seeded["dst"].connect() as d:
        for table in Base.metadata.sorted_tables:
            if table is ArcaAccessTicket.__table__:  # live credentials stay where they are
                assert s.execute(select(table)).all() and not d.execute(select(table)).all()
                continue
            assert s.execute(select(table)).all() and sorted(s.execute(select(table)).all()) == sorted(
                d.execute(select(table)).all()
            ), table.name
        lock = d.execute(select(Invoice.locked_at).where(Invoice.invoice_number == "00002-00000011")).scalar()
        assert lock == datetime(2026, 12, 1, 9, 30, 15, 123456)  # microseconds kept, no tz shift
    for path in (tmp_path / "src").rglob("*.pdf"):
        assert (tmp_path / "dst" / path.relative_to(tmp_path / "src")).read_bytes() == path.read_bytes()
    assert verify_only(open_source(SRC_URL), seeded["dst"], dst_storage, TODAY) == []


def test_copy_keeps_a_credit_note_linked_to_its_invoice(seeded, src_storage, dst_storage):
    with Session(seeded["src"]) as s:
        sale = s.execute(select(Invoice).where(Invoice.invoice_number == "00002-00000011")).scalar_one()
        note = _add_invoice(s, src_storage, "00002-00000001", issue_date=RECENT)
        note.document_kind, note.cancels_invoice_id = "credit_note", sale.id
        sale_id, note_id = sale.id, note.id
        s.commit()

    report = _preflight(seeded, src_storage, dst_storage)
    assert report.ok, report.problems
    assert report.locked_totals[EXCLUSION] == Decimal("0.00")  # the pair cancels out in the window

    copy_all(open_source(SRC_URL), seeded["dst"], src_storage, dst_storage, TODAY)
    with seeded["dst"].connect() as d:
        copied = d.execute(select(Invoice.document_kind, Invoice.cancels_invoice_id).where(Invoice.id == note_id)).one()
    assert tuple(copied) == ("credit_note", sale_id)
    assert verify_only(open_source(SRC_URL), seeded["dst"], dst_storage, TODAY) == []


def test_copy_keeps_a_credit_note_issuance_linked_to_its_invoices(seeded, src_storage, dst_storage):
    with Session(seeded["src"]) as s:
        sale = s.execute(select(ArcaIssuance)).scalar_one()
        note = ArcaIssuance(
            id=str(uuid.uuid4()), environment="homologacion", invoice_type="E", point_of_sale=4, number=1,
            request_id=2, document_kind="credit_note", cancels_issuance_id=sale.id,
            request_json='{"arca": {}, "printed": {}}', state="rejected", created_at=datetime(2026, 12, 2, 10, 0),
        )
        s.add(note)
        s.flush()
        sale.resolution_note = "rewritten after its credit note"  # so the table no longer lists it first
        sale_id, note_id = sale.id, note.id
        s.commit()

    copy_all(open_source(SRC_URL), seeded["dst"], src_storage, dst_storage, TODAY)
    with seeded["dst"].connect() as d:
        copied = d.execute(
            select(ArcaIssuance.document_kind, ArcaIssuance.cancels_issuance_id).where(ArcaIssuance.id == note_id)
        ).one()
    assert tuple(copied) == ("credit_note", sale_id)
    assert verify_only(open_source(SRC_URL), seeded["dst"], dst_storage, TODAY) == []


def test_preflight_flags_a_credit_note_without_its_invoice(seeded, src_storage, dst_storage):
    with Session(seeded["src"]) as s:
        _add_invoice(s, src_storage, "00002-00000002").document_kind = "credit_note"
        s.commit()
    report = _preflight(seeded, src_storage, dst_storage)
    assert not report.ok
    assert any("00002-00000002" in p and "factura que anula" in p for p in report.problems)


def test_second_copy_is_refused_and_changes_nothing(seeded, src_storage, dst_storage):
    copy_all(open_source(SRC_URL), seeded["dst"], src_storage, dst_storage, TODAY)

    with pytest.raises(CopyError, match="not empty"):
        copy_all(open_source(SRC_URL), seeded["dst"], src_storage, dst_storage, TODAY)
    assert _count(seeded["dst"], Invoice) == 3


def test_failed_verification_commits_nothing(seeded, src_storage, dst_storage, monkeypatch):
    monkeypatch.setattr(copy_data, "verify", lambda *args: ["simulated difference"])

    with pytest.raises(CopyError, match="simulated difference"):
        copy_all(open_source(SRC_URL), seeded["dst"], src_storage, dst_storage, TODAY)
    assert _count(seeded["dst"], Invoice) == 0
    assert _count(seeded["dst"], StoredFile) == 0


def test_verify_only_reports_changed_values(seeded, src_storage, dst_storage):
    copy_all(open_source(SRC_URL), seeded["dst"], src_storage, dst_storage, TODAY)
    with seeded["dst"].begin() as conn:
        conn.execute(update(Invoice).where(Invoice.invoice_number == "00002-00000011")
                     .values(total_ars=Decimal("1.00")))

    problems = verify_only(open_source(SRC_URL), seeded["dst"], dst_storage, TODAY)

    assert any(p.startswith("invoice (") and "total_ars" in p for p in problems)
    assert any(p.startswith("all-time locked total differs") for p in problems)
    assert any(p.startswith(f"{EXCLUSION} locked total differs") for p in problems)


def test_verify_only_reports_missing_target_pdf(seeded, src_storage, dst_storage, tmp_path):
    copy_all(open_source(SRC_URL), seeded["dst"], src_storage, dst_storage, TODAY)
    next((tmp_path / "dst").rglob("*.pdf")).unlink()

    problems = verify_only(open_source(SRC_URL), seeded["dst"], dst_storage, TODAY)

    assert len(problems) == 1 and problems[0].startswith("target PDF missing")


def test_source_connections_are_read_only(seeded):
    with open_source(SRC_URL).connect() as conn, pytest.raises(DBAPIError, match="read-only"):
        conn.execute(text("DELETE FROM user_settings"))


# --- PDFs -------------------------------------------------------------------

def test_pdf_copy_is_idempotent(seeded, src_storage, dst_storage):
    with seeded["src"].connect() as source:
        first = copy_pdfs(source, src_storage, dst_storage)
        second = copy_pdfs(source, src_storage, dst_storage)

    assert (first.uploaded, first.already_present) == (3, 0)
    assert (second.uploaded, second.already_present) == (0, 3)


def test_pdf_copy_never_overwrites_a_different_object(seeded, src_storage, dst_storage):
    with seeded["src"].connect() as source:
        key = source.execute(select(StoredFile.relative_path).limit(1)).scalar()
        dst_storage.put(key, b"%PDF-something else", "application/pdf")
        with pytest.raises(CopyError, match="different object"):
            copy_pdfs(source, src_storage, dst_storage)
    assert dst_storage.get(key) == b"%PDF-something else"


def test_pdf_copy_catches_a_corrupted_upload(seeded, src_storage, tmp_path):
    class CorruptingStorage(LocalStorage):
        def put(self, key, data, content_type):
            super().put(key, data + b"\n", content_type)

    with seeded["src"].connect() as source, pytest.raises(CopyError, match="does not read back"):
        copy_pdfs(source, src_storage, CorruptingStorage(tmp_path / "dst"))


# --- Command line -----------------------------------------------------------

def _main_args(tmp_path, *extra):
    return ["--source-url", SRC_URL, "--source-data-dir", str(tmp_path / "src"),
            "--target-storage", "local", "--target-data-dir", str(tmp_path / "dst"), *extra]


def test_main_dry_run_then_copy_then_verify(seeded, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TARGET_DATABASE_URL", DST_URL)

    assert copy_data.main(_main_args(tmp_path, "--dry-run")) == 0
    assert _count(seeded["dst"], Invoice) == 0
    assert not (tmp_path / "dst").exists()

    monkeypatch.setattr("builtins.input", lambda prompt: "wrong-host")
    assert copy_data.main(_main_args(tmp_path)) == 1
    assert _count(seeded["dst"], Invoice) == 0

    monkeypatch.setattr("builtins.input", lambda prompt: make_url(DST_URL).host)
    assert copy_data.main(_main_args(tmp_path)) == 0
    assert _count(seeded["dst"], Invoice) == 3

    assert copy_data.main(_main_args(tmp_path, "--verify-only")) == 0
    out = capsys.readouterr().out
    assert f":{make_url(DST_URL).password}@" not in out  # credentials never printed


def test_no_confirmation_input_writes_nothing(seeded, tmp_path, monkeypatch):
    def closed_stdin(prompt):
        raise EOFError

    monkeypatch.setenv("TARGET_DATABASE_URL", DST_URL)
    monkeypatch.setattr("builtins.input", closed_stdin)

    assert copy_data.main(_main_args(tmp_path)) == 1
    assert _count(seeded["dst"], Invoice) == 0
    assert not (tmp_path / "dst").exists()


def test_main_stops_on_preflight_problems(seeded, src_storage, tmp_path, monkeypatch, capsys):
    with Session(seeded["src"]) as s:
        _add_invoice(s, src_storage, None, locked=False)
        s.commit()
    monkeypatch.setenv("TARGET_DATABASE_URL", DST_URL)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("must not ask to confirm"))

    assert copy_data.main(_main_args(tmp_path)) == 1
    assert "PROBLEM: invoice no number" in capsys.readouterr().out
    assert _count(seeded["dst"], Invoice) == 0


@pytest.mark.parametrize("bad", [
    "postgresql://u:p@ep-x-pooler.c-2.sa-east-1.aws.neon.tech/neondb",  # pooled host
    "",  # nothing given
])
def test_target_url_is_validated(bad, monkeypatch):
    monkeypatch.setenv("TARGET_DATABASE_URL", bad)
    monkeypatch.setattr(copy_data.getpass, "getpass", lambda prompt: "")
    with pytest.raises(CopyError):
        copy_data.ask_target_url()


def test_same_source_and_target_is_refused(dbs, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TARGET_DATABASE_URL", SRC_URL)
    assert copy_data.main(_main_args(tmp_path, "--dry-run")) == 1
    assert "same database" in capsys.readouterr().err
