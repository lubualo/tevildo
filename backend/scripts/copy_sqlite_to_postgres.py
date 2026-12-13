"""
One-time copy of the legacy SQLite database into Postgres.

Usage (inside the backend container):
    python -m scripts.copy_sqlite_to_postgres /app/data/app.db
    python -m scripts.copy_sqlite_to_postgres /app/data/app.db --verify-only

Target is settings.database_url (DATABASE_URL). The target must already be
migrated to the same Alembic revision as the source.

Audit-safety guarantees:
- Every value is copied as stored: nothing is recomputed (FX snapshots,
  totals, lock timestamps stay exactly as they were).
- Refuses to write into a target that already has data.
- Everything is inserted in one transaction; any verification failure
  rolls the whole copy back.
- Verification compares every row of every table, the locked ARS total,
  and re-hashes every stored PDF against stored_file.sha256.
"""
import argparse
import hashlib
import sys
from decimal import Decimal
from pathlib import Path

from sqlalchemy import Numeric, func, inspect, select, text
from sqlalchemy.engine import Connection

from app.database import Base, engine as target_engine, make_engine
from app.models import Invoice, StoredFile  # noqa: F401  (registers all models)
from app.settings import settings

TABLES = Base.metadata.sorted_tables  # FK-dependency order


class VerificationError(Exception):
    pass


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


def check_schema(source: Connection, target: Connection) -> None:
    src_rev, dst_rev = _alembic_version(source), _alembic_version(target)
    if src_rev != dst_rev:
        raise VerificationError(
            f"Alembic revision mismatch: source={src_rev} target={dst_rev}. "
            "Run migrations on the target first."
        )
    src_insp = inspect(source)
    for table in TABLES:
        src_cols = {c["name"] for c in src_insp.get_columns(table.name)}
        model_cols = {c.name for c in table.columns}
        if src_cols != model_cols:
            raise VerificationError(
                f"{table.name}: source columns {sorted(src_cols)} != model columns {sorted(model_cols)}"
            )


def copy_rows(source: Connection, target: Connection) -> None:
    for table in TABLES:
        count = target.execute(select(func.count()).select_from(table)).scalar()
        if count:
            raise VerificationError(f"Target table {table.name} is not empty ({count} rows); refusing to copy.")

    for table in TABLES:
        rows = [_normalize(table, dict(r)) for r in source.execute(select(table)).mappings()]
        if rows:
            target.execute(table.insert(), rows)
        print(f"  copied {table.name}: {len(rows)} rows")


def verify(source: Connection, target: Connection, data_dir: Path) -> None:
    problems = []

    for table in TABLES:
        src, dst = _rows(source, table), _rows(target, table)
        if len(src) != len(dst):
            problems.append(f"{table.name}: row count source={len(src)} target={len(dst)}")
            continue
        for key, src_row in src.items():
            if dst.get(key) != src_row:
                problems.append(f"{table.name} {key}: source={src_row} target={dst.get(key)}")
        print(f"  {table.name}: {len(src)} rows match")

    locked_total = (
        select(func.coalesce(func.sum(Invoice.total_ars), 0))
        .where(Invoice.locked_at.isnot(None))
    )
    src_total = Decimal(str(source.execute(locked_total).scalar())).quantize(Decimal("0.01"))
    dst_total = Decimal(str(target.execute(locked_total).scalar())).quantize(Decimal("0.01"))
    print(f"  locked total_ars: source={src_total} target={dst_total}")
    if src_total != dst_total:
        problems.append(f"locked total_ars mismatch: {src_total} != {dst_total}")

    for sf in target.execute(select(StoredFile.__table__)).mappings():
        path = data_dir / sf["relative_path"]
        if not path.is_file():
            problems.append(f"stored_file {sf['id']}: file missing at {sf['relative_path']}")
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != sf["sha256"]:
            problems.append(f"stored_file {sf['id']}: sha256 mismatch for {sf['relative_path']}")
    print("  PDF sha256 re-check done")

    if problems:
        raise VerificationError("Verification failed:\n  - " + "\n  - ".join(problems))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sqlite_path", type=Path, help="Path to the legacy app.db")
    parser.add_argument("--verify-only", action="store_true", help="Only compare source and target, write nothing")
    args = parser.parse_args()

    if not args.sqlite_path.is_file():
        print(f"SQLite file not found: {args.sqlite_path}", file=sys.stderr)
        return 1

    source_engine = make_engine(f"sqlite:///file:{args.sqlite_path.resolve().as_posix()}?mode=ro&uri=true")
    print(f"Source: {args.sqlite_path}")
    print(f"Target: {target_engine.url.render_as_string(hide_password=True)}")

    try:
        with source_engine.connect() as source, target_engine.connect() as target:
            check_schema(source, target)
            target.rollback()  # end the autobegun read-only transaction
            with target.begin():
                if not args.verify_only:
                    print("Copying...")
                    copy_rows(source, target)
                print("Verifying...")
                verify(source, target, settings.tevildo_data_dir)
    except VerificationError as exc:
        print(f"\nFAILED (nothing committed): {exc}", file=sys.stderr)
        return 1

    print("\nOK: copy committed and verified." if not args.verify_only else "\nOK: source and target match.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
