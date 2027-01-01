"""
Copy Tevildo's data into an empty, migrated database and its PDF storage,
then prove the copy is exact.

Used once to move the local data to production (local Postgres + local PDFs
-> Neon + Vercel Blob), and for the legacy SQLite -> local Postgres copy.

Usage (in the `ops` container, see `make copy-data` / `make copy-sqlite`):
    python -m scripts.copy_data --target-storage blob --dry-run
    python -m scripts.copy_data --target-storage blob
    python -m scripts.copy_data --target-storage blob --verify-only

Source: --source-url (default SOURCE_DATABASE_URL), opened read-only, and the
    PDFs under --source-data-dir.
Target: TARGET_DATABASE_URL (asked for, hidden, when unset) and either the
    private Blob store of BLOB_READ_WRITE_TOKEN (asked for when unset) or a
    local directory (--target-data-dir). The app's own DATABASE_URL is never
    used, so a missing target can't fall back to the local database.

Audit-safety guarantees:
- Pre-flight, read-only: same Alembic revision and columns on both sides,
  target database empty, every invoice complete (the lock rule), every source
  PDF present and matching its SHA-256, target storage reachable. Any problem
  stops the run before anything is written.
- ARCA access tickets are never copied (NOT_COPIED); every other table is.
- Every value is copied as stored: nothing is recomputed (FX snapshots,
  totals, lock timestamps stay exactly as they were).
- PDFs go first, write-once: an object already in the target must match its
  SHA-256, and every uploaded object is read back and re-hashed. A failed run
  leaves at most verified PDFs behind; running it again completes cleanly.
- All rows are inserted in one transaction, which commits only if every row of
  every table, the all-time locked total and the locked total of every
  Monotributo window (services/windows.py), and every PDF read back through
  the target storage match the source.
"""
import argparse
import getpass
import os
import sys
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import Numeric, event, func, inspect, select, text
from sqlalchemy.engine import Connection, Engine, make_url

from app.database import Base, make_engine
from app.models import ArcaAccessTicket, ArcaIssuance, Invoice, StoredFile  # noqa: F401  (registers all models)
from app.services.invoice_rules import describe_missing, missing_lock_fields
from app.services.storage import (
    BlobStorage,
    LocalStorage,
    Storage,
    StorageError,
    StorageNotFound,
    sha256_hex,
)
from app.services.windows import argentina_today, invoices_between, monotributo_windows, window_totals
from app.settings import normalize_postgres_url

# Live ARCA credentials, valid for hours and only for the certificate that got them
NOT_COPIED = {ArcaAccessTicket.__tablename__}
TABLES = [table for table in Base.metadata.sorted_tables if table.name not in NOT_COPIED]  # FK-dependency order
# A credit note points at its invoice, and its issuance at the invoice's: rows
# of the same table, so the ones pointed at go in first
SELF_REFERENCES = {Invoice.__table__: "cancels_invoice_id", ArcaIssuance.__table__: "cancels_issuance_id"}
CENTS = Decimal("0.01")
# Never written: looking it up proves the target storage credentials work.
STORAGE_PROBE_KEY = "tevildo-copy-probe/does-not-exist.pdf"


class CopyError(Exception):
    """The copy can't go ahead or didn't verify; nothing was committed."""


# --- Rows -------------------------------------------------------------------

def _alembic_version(conn: Connection) -> str | None:
    if not inspect(conn).has_table("alembic_version"):
        return None
    return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def _normalize(table, row: dict) -> dict:
    """Quantize Numeric columns to their declared scale (SQLite stores REAL)."""
    out = dict(row)
    for col in table.columns:
        value = out.get(col.name)
        if isinstance(col.type, Numeric) and value is not None and col.type.scale is not None:
            out[col.name] = Decimal(str(value)).quantize(Decimal(1).scaleb(-col.type.scale))
    return out


def _rows(conn: Connection, table) -> dict:
    pk = [c.name for c in table.primary_key.columns]
    result = {}
    for row in conn.execute(select(table)).mappings():
        row = _normalize(table, dict(row))
        result[tuple(row[k] for k in pk)] = row
    return result


def _stored_files(conn: Connection) -> list[dict]:
    table = StoredFile.__table__
    return [dict(r) for r in conn.execute(select(table).order_by(table.c.relative_path)).mappings()]


def locked_totals(conn: Connection, today: date) -> dict[str, Decimal]:
    """ARS total of locked invoices: all time, and per Monotributo window (by its label)."""
    all_time = conn.execute(
        select(func.coalesce(func.sum(Invoice.total_ars), 0)).where(Invoice.locked_at.isnot(None))
    ).scalar()
    totals = {"all-time": Decimal(all_time).quantize(CENTS)}
    windows = monotributo_windows(today)
    rows = conn.execute(invoices_between(*windows.span)).all()
    for window in windows.all():
        totals[window.label] = window_totals(window, rows).locked_total.quantize(CENTS)
    return totals


def check_schema(source: Connection, target: Connection) -> None:
    src_rev, dst_rev = _alembic_version(source), _alembic_version(target)
    if src_rev is None or src_rev != dst_rev:
        raise CopyError(
            f"Alembic revision mismatch: source={src_rev} target={dst_rev}. "
            "Both sides must be migrated to the same revision first."
        )
    for side, conn in (("source", source), ("target", target)):
        insp = inspect(conn)
        for table in TABLES:
            cols = {c["name"] for c in insp.get_columns(table.name)}
            model_cols = {c.name for c in table.columns}
            if cols != model_cols:
                raise CopyError(f"{side} {table.name}: columns {sorted(cols)} != model columns {sorted(model_cols)}")


# --- Pre-flight -------------------------------------------------------------

@dataclass
class Preflight:
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    invoices: int = 0
    locked: int = 0
    files: int = 0
    file_bytes: int = 0
    already_in_target: int = 0
    locked_totals: dict[str, Decimal] = field(default_factory=dict)  # all-time and per window

    @property
    def ok(self) -> bool:
        return not self.problems


def check_target_empty(target: Connection) -> list[str]:
    problems = []
    for table in TABLES:
        count = target.execute(select(func.count()).select_from(table)).scalar()
        if count:
            problems.append(f"target table {table.name} is not empty ({count} rows)")
    return problems


def _invoice_label(row: dict) -> str:
    return f"{row['invoice_number'] or 'no number'} (id {row['id']})"


def check_invoices(source: Connection, report: Preflight) -> None:
    """Every invoice must be complete under the lock rule; unlocked ones are noted."""
    table = Invoice.__table__
    rows = [_normalize(table, dict(r)) for r in source.execute(select(table).order_by(table.c.issue_date)).mappings()]
    report.invoices = len(rows)
    report.locked = sum(1 for r in rows if r["locked_at"] is not None)
    for row in rows:
        missing = missing_lock_fields(SimpleNamespace(**row))
        if missing:
            report.problems.append(f"invoice {_invoice_label(row)} is incomplete: missing {describe_missing(missing)}")
        elif row["locked_at"] is None:
            report.notes.append(f"invoice {_invoice_label(row)} is complete but not locked")


def check_source_pdfs(source: Connection, source_storage: Storage, report: Preflight) -> None:
    files = _stored_files(source)
    file_ids = {f["id"] for f in files}
    report.files = len(files)
    for inv in source.execute(select(Invoice.__table__)).mappings():
        if inv["stored_file_id"] not in file_ids:
            report.problems.append(f"invoice {_invoice_label(inv)} points to a missing stored_file row")
    for sf in files:
        try:
            data = source_storage.get(sf["relative_path"])
        except StorageNotFound:
            report.problems.append(f"source PDF missing: {sf['relative_path']} (stored_file {sf['id']})")
            continue
        if sha256_hex(data) != sf["sha256"]:
            report.problems.append(f"source PDF does not match its SHA-256: {sf['relative_path']}")
            continue
        report.file_bytes += len(data)


def check_target_storage(source: Connection, target_storage: Storage, report: Preflight) -> None:
    try:
        target_storage.exists(STORAGE_PROBE_KEY)
        report.already_in_target = sum(
            1 for sf in _stored_files(source) if target_storage.exists(sf["relative_path"])
        )
    except StorageError as exc:
        report.problems.append(f"target storage is not reachable ({type(exc).__name__}); check its credentials")


def preflight(
    source: Connection, target: Connection, source_storage: Storage, target_storage: Storage, today: date
) -> Preflight:
    """Read-only checks; the copy runs only when this reports no problems."""
    check_schema(source, target)
    report = Preflight()
    report.problems += check_target_empty(target)
    check_invoices(source, report)
    check_source_pdfs(source, source_storage, report)
    check_target_storage(source, target_storage, report)
    report.locked_totals = locked_totals(source, today)
    return report


# --- Copy -------------------------------------------------------------------

@dataclass
class PdfCopy:
    uploaded: int = 0
    already_present: int = 0


def copy_pdfs(source: Connection, source_storage: Storage, target_storage: Storage) -> PdfCopy:
    """Write-once upload with read-back verification of every object."""
    result = PdfCopy()
    for sf in _stored_files(source):
        key, expected = sf["relative_path"], sf["sha256"]
        data = source_storage.get(key)
        if sha256_hex(data) != expected:
            raise CopyError(f"source PDF does not match its SHA-256: {key}")
        if target_storage.exists(key):
            if sha256_hex(target_storage.get(key)) != expected:
                raise CopyError(f"target already has a different object at {key}; not overwriting")
            result.already_present += 1
            continue
        target_storage.put(key, data, sf["mime_type"])
        if sha256_hex(target_storage.get(key)) != expected:
            raise CopyError(f"uploaded PDF does not read back with the same SHA-256: {key}")
        result.uploaded += 1
    return result


def copy_rows(source: Connection, target: Connection) -> dict[str, int]:
    problems = check_target_empty(target)
    if problems:
        raise CopyError("refusing to copy: " + "; ".join(problems))
    counts = {}
    for table in TABLES:
        rows = [_normalize(table, dict(r)) for r in source.execute(select(table)).mappings()]
        reference = SELF_REFERENCES.get(table)
        if reference:
            rows.sort(key=lambda row: row[reference] is not None)
        if rows:
            target.execute(table.insert(), rows)
        counts[table.name] = len(rows)
    return counts


def verify(source: Connection, target: Connection, target_storage: Storage, today: date) -> list[str]:
    """Differences between source and target (empty when the copy is exact)."""
    problems = []
    for table in TABLES:
        src, dst = _rows(source, table), _rows(target, table)
        if src.keys() != dst.keys():
            problems.append(f"{table.name}: rows differ (source={len(src)}, target={len(dst)})")
            continue
        for key, src_row in src.items():
            if dst[key] != src_row:
                changed = sorted(c for c in src_row if src_row[c] != dst[key].get(c))
                problems.append(f"{table.name} {key}: columns differ: {', '.join(changed)}")

    src_totals, dst_totals = locked_totals(source, today), locked_totals(target, today)
    for label, src_total in src_totals.items():
        if src_total != dst_totals[label]:
            problems.append(f"{label} locked total differs: source={src_total} target={dst_totals[label]}")

    for sf in _stored_files(target):
        try:
            data = target_storage.get(sf["relative_path"])
        except StorageNotFound:
            problems.append(f"target PDF missing: {sf['relative_path']}")
            continue
        if sha256_hex(data) != sf["sha256"]:
            problems.append(f"target PDF does not match its SHA-256: {sf['relative_path']}")
    return problems


def copy_all(
    source_engine: Engine, target_engine: Engine, source_storage: Storage, target_storage: Storage, today: date
) -> tuple[PdfCopy, dict[str, int]]:
    """PDFs first, then every row in one transaction that commits only if verify() is clean."""
    with source_engine.connect() as source:
        pdfs = copy_pdfs(source, source_storage, target_storage)
        with target_engine.connect() as target, target.begin():
            counts = copy_rows(source, target)
            problems = verify(source, target, target_storage, today)
            if problems:
                raise CopyError("verification failed, nothing committed:\n  - " + "\n  - ".join(problems))
    return pdfs, counts


def verify_only(source_engine: Engine, target_engine: Engine, target_storage: Storage, today: date) -> list[str]:
    with source_engine.connect() as source, target_engine.connect() as target:
        check_schema(source, target)
        return verify(source, target, target_storage, today)


# --- Command line -----------------------------------------------------------

def open_source(url: str) -> Engine:
    """Source engine that can't write: SQLite read-only mode, Postgres read-only sessions."""
    engine = make_engine(url)
    if url.startswith("sqlite"):
        return engine  # read-only through the URL (mode=ro)

    @event.listens_for(engine, "connect")
    def _read_only(dbapi_conn, connection_record):
        with dbapi_conn.cursor() as cursor:
            cursor.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        dbapi_conn.commit()

    return engine


def describe_target(url: str) -> str:
    u = make_url(url)
    return f"{u.host or 'local file'}/{u.database}"


def blob_store_label() -> str:
    """Store id from the token (vercel_blob_rw_<storeid>_<secret>): not secret, helps pick the right store."""
    parts = os.environ.get("BLOB_READ_WRITE_TOKEN", "").split("_")
    return f"Vercel Blob store {parts[3]}" if len(parts) > 4 else "Vercel Blob (OIDC)"


def ask_target_url() -> str:
    url = os.environ.get("TARGET_DATABASE_URL", "").strip()
    if not url:
        url = getpass.getpass("Target database URL (direct connection, not -pooler; input hidden): ").strip()
    if not url:
        raise CopyError("no target database URL given")
    url = normalize_postgres_url(url)
    if "-pooler." in (make_url(url).host or ""):
        raise CopyError("use the direct (unpooled) connection string, not the -pooler host")
    return url


def make_target_storage(kind: str, target_data_dir: Path | None) -> Storage:
    if kind == "local":
        if target_data_dir is None:
            raise CopyError("--target-data-dir is required with --target-storage local")
        return LocalStorage(target_data_dir)
    if not (os.environ.get("BLOB_READ_WRITE_TOKEN") or os.environ.get("VERCEL_OIDC_TOKEN")):
        token = getpass.getpass("Blob read-write token of the target store (input hidden): ").strip()
        if not token:
            raise CopyError("no Blob token given")
        os.environ["BLOB_READ_WRITE_TOKEN"] = token  # this process only, never written anywhere
    return BlobStorage()


def confirm(target_host: str) -> bool:
    """Typed confirmation; no input (closed stdin, Ctrl+C/Ctrl+D) means no."""
    try:
        answer = input(f"\nType the target host ({target_host}) to copy into it: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer == target_host


def print_preflight(report: Preflight) -> None:
    print(f"  invoices: {report.invoices} ({report.locked} locked)")
    print(f"  PDFs: {report.files} ({report.file_bytes / 1024:.0f} KB), already in target storage: {report.already_in_target}")
    for label, total in report.locked_totals.items():
        print(f"  locked total, {label}: ARS {total:,}")
    for note in report.notes:
        print(f"  note: {note}")
    for problem in report.problems:
        print(f"  PROBLEM: {problem}")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source-url", default=os.environ.get("SOURCE_DATABASE_URL"),
                        help="Source database (default: SOURCE_DATABASE_URL)")
    parser.add_argument("--source-data-dir", type=Path, default=Path("/app/data"),
                        help="Root of the source PDFs (default: /app/data)")
    parser.add_argument("--target-storage", choices=("blob", "local"), required=True)
    parser.add_argument("--target-data-dir", type=Path, help="Root of the target PDFs (local storage only)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Pre-flight report only, write nothing")
    mode.add_argument("--verify-only", action="store_true", help="Compare source and target, write nothing")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    today = argentina_today()
    try:
        if not args.source_url:
            raise CopyError("no source database: pass --source-url or set SOURCE_DATABASE_URL")
        target_url = ask_target_url()
        if make_url(target_url) == make_url(normalize_postgres_url(args.source_url)):
            raise CopyError("source and target are the same database")
        target_storage = make_target_storage(args.target_storage, args.target_data_dir)
        source_storage = LocalStorage(args.source_data_dir)
        storage_label = (
            blob_store_label() if args.target_storage == "blob" else f"local directory {args.target_data_dir}"
        )

        source_engine, target_engine = open_source(args.source_url), make_engine(target_url)
        print(f"Source:  {describe_target(args.source_url)} + PDFs under {args.source_data_dir}")
        print(f"Target:  {describe_target(target_url)} + {storage_label}")

        if args.verify_only:
            print("\nVerifying (read-only)...")
            problems = verify_only(source_engine, target_engine, target_storage, today)
            if problems:
                raise CopyError("source and target differ:\n  - " + "\n  - ".join(problems))
            print("OK: every row, every locked total and every PDF match.")
            return 0

        print("\nPre-flight (read-only)...")
        with source_engine.connect() as source, target_engine.connect() as target:
            report = preflight(source, target, source_storage, target_storage, today)
        print_preflight(report)
        if not report.ok:
            raise CopyError(f"{len(report.problems)} pre-flight problem(s); nothing was written")
        if args.dry_run:
            print("\nOK: pre-flight passed (dry run, nothing written).")
            return 0

        target_host = make_url(target_url).host or "localhost"
        if not confirm(target_host):
            print("Not confirmed; nothing was written.")
            return 1

        print("\nCopying PDFs, then rows (one transaction)...")
        pdfs, counts = copy_all(source_engine, target_engine, source_storage, target_storage, today)
        print(f"  PDFs: {pdfs.uploaded} uploaded and read back, {pdfs.already_present} already present and verified")
        for name, count in counts.items():
            print(f"  {name}: {count} rows")
        print("\nOK: copy committed and verified (rows, locked totals, every PDF through the target storage).")
        return 0
    except CopyError as exc:
        print(f"\nFAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
