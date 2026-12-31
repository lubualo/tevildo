"""
Check a deployment against the local data, over HTTPS, the way the browser
sees it.

Usage (in the `ops` container, see `make verify-prod`):
    python -m scripts.verify_deployment --url https://<deployment>.vercel.app

Expected values come from the local database (DATABASE_URL). The password is
asked for, hidden; nothing secret is printed. Exits non-zero on any failure.

Checks:
- Signed out: API routes answer 401, pages redirect to /login.
- Signed in: the same invoices with the same fields (amounts, FX snapshot,
  lock timestamps); every PDF downloads with its recorded SHA-256; the
  Monotributo status (every window's totals, counts and pending invoices,
  exclusion vs K, recategorization projections, activity start date), computed
  locally by the same service and compared field by field; the current
  category table; the Excel summary blocks, the accountant ZIP (the windows'
  locked invoices) and the backup (same PDFs, nothing listed as missing).
- After logout the session no longer works.

The usage endpoint creates the settings row when it is missing, so it is only
called once the invoices match: running this before the data copy can't
leave the target non-empty.
"""
import argparse
import getpass
import hashlib
import io
import json
import os
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

import httpx
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.engine import Connection

from app.database import engine
from app.models import Invoice, MonotributoCategoryLimit, MonotributoCategoryVersion, StoredFile
from app.services.excel_report import SUMMARY_SHEET
from app.services.monotributo_status import MonotributoStatus, load_status, status_to_json
from app.services.report_summary import NOT_APPLICABLE, status_summary
from app.services.windows import argentina_today
from app.settings import settings

TIMEOUT_SECONDS = 60
# Columns compared per invoice; Numeric ones with their scale.
INVOICE_FIELDS = (
    "status", "issue_date", "invoice_type", "invoice_number", "client_name", "client_tax_id",
    "currency", "fx_date", "fx_source", "notes", "document_kind", "cancels_invoice_id",
)
INVOICE_MONEY = {"total_original": 2, "total_ars": 2, "fx_rate": 6}
CENTS = Decimal("0.01")
SIGNED_OUT_API = ("/api/invoices", "/api/reports/backup", "/api/monotributo/usage")
SIGNED_OUT_PAGES = ("/", "/invoices", "/settings")
# Vercel's header for "Protection Bypass for Automation" (protected previews).
BYPASS_HEADER = "x-vercel-protection-bypass"


@dataclass
class Result:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Expected:
    invoices: dict[str, dict]  # invoice id -> row
    sha256: dict[str, str]  # invoice id -> stored_file.sha256
    status: MonotributoStatus  # computed locally by the service the deployment runs
    export_ids: set[str]  # locked invoices inside the Monotributo windows (Excel, accountant ZIP)
    category_version: dict | None  # {"name", "valid_from"} of the current version
    category_limits: dict[str, tuple[Decimal, Decimal]] = field(default_factory=dict)


def _decimal(value, scale: int) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value)).quantize(Decimal(1).scaleb(-scale))


def load_expected(conn: Connection, today: date) -> Expected:
    """Everything a deployment should show, read from the local database."""
    rows = {r["id"]: dict(r) for r in conn.execute(select(Invoice.__table__)).mappings()}
    files = {r["id"]: r["sha256"] for r in conn.execute(select(StoredFile.id, StoredFile.sha256)).mappings()}
    status = load_status(conn, today)
    date_from, date_to = (d.isoformat() for d in status.windows.span)
    export_ids = {
        i for i, r in rows.items()
        if r["locked_at"] is not None and r["issue_date"] and date_from <= r["issue_date"] <= date_to
    }
    version = conn.execute(
        select(MonotributoCategoryVersion.__table__)
        .where(MonotributoCategoryVersion.valid_to.is_(None))
        .order_by(MonotributoCategoryVersion.valid_from.desc())
    ).mappings().first()
    limits = {}
    if version:
        for lim in conn.execute(
            select(MonotributoCategoryLimit.__table__).where(MonotributoCategoryLimit.version_id == version["id"])
        ).mappings():
            limits[lim["category_letter"]] = (
                _decimal(lim["annual_income_limit_services"], 2), _decimal(lim["annual_income_limit_goods"], 2)
            )
    return Expected(
        invoices=rows,
        sha256={i: files.get(r["stored_file_id"]) for i, r in rows.items()},
        status=status,
        export_ids=export_ids,
        category_version={"name": version["name"], "valid_from": version["valid_from"]} if version else None,
        category_limits=limits,
    )


# --- Comparisons (pure) -----------------------------------------------------

def _as_datetime(value) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)


def compare_invoice(expected: dict, actual: dict) -> list[str]:
    """Names of the fields that differ between a local row and the API response."""
    diffs = [name for name in INVOICE_FIELDS if expected.get(name) != actual.get(name)]
    diffs += [
        name for name, scale in INVOICE_MONEY.items()
        if _decimal(expected.get(name), scale) != _decimal(actual.get(name), scale)
    ]
    if _as_datetime(expected.get("locked_at")) != _as_datetime(actual.get("locked_at")):
        diffs.append("locked_at")
    return diffs


def compare_invoices(exp: Expected, api_invoices: list[dict]) -> list[str]:
    actual = {inv["id"]: inv for inv in api_invoices}
    problems = []
    for missing in sorted(exp.invoices.keys() - actual.keys()):
        problems.append(f"missing on the deployment: {exp.invoices[missing]['invoice_number'] or missing}")
    for extra in sorted(actual.keys() - exp.invoices.keys()):
        problems.append(f"only on the deployment: {actual[extra].get('invoice_number') or extra}")
    for inv_id in sorted(exp.invoices.keys() & actual.keys()):
        diffs = compare_invoice(exp.invoices[inv_id], actual[inv_id])
        if diffs:
            problems.append(f"{exp.invoices[inv_id]['invoice_number'] or inv_id}: {', '.join(diffs)} differ")
    return problems


def json_differences(expected, actual, path: str = "") -> list[str]:
    """Paths of the leaves that differ between two JSON values."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        diffs = []
        for key in sorted(expected.keys() | actual.keys()):
            sub = f"{path}.{key}" if path else key
            if key not in expected or key not in actual:
                diffs.append(sub)
            else:
                diffs += json_differences(expected[key], actual[key], sub)
        return diffs
    if isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        return [d for i, (e, a) in enumerate(zip(expected, actual)) for d in json_differences(e, a, f"{path}[{i}]")]
    return [] if expected == actual else [path]


def _summary_value(value, kind: str):
    """A Summary cell (or an expected SummaryRow value) in comparable form."""
    if value is None or value == NOT_APPLICABLE:
        return NOT_APPLICABLE
    if kind in ("money", "percent"):
        return Decimal(str(value)).quantize(CENTS)
    if kind == "int":
        return int(value)
    return str(value)


def excel_summary_differences(status: MonotributoStatus, sheet_rows: list[tuple]) -> list[str]:
    """Compare the workbook's Summary blocks with the blocks computed locally."""
    cells = [(row[0], row[1] if len(row) > 1 else None) for row in sheet_rows]
    problems = []
    for block in status_summary(status):
        titles = [i for i, (a, _) in enumerate(cells) if a == block.title]
        if not titles:
            problems.append(f"missing block {block.title!r}")
            continue
        found = {}
        for label, value in cells[titles[0] + 1:]:
            if label is None:
                break
            found[label] = value
        for row in block.rows:
            want = _summary_value(row.value, row.kind)
            got = _summary_value(found.get(row.label), row.kind) if row.label in found else "(missing)"
            if got != want:
                problems.append(f"{block.title} / {row.label}: deployment={got} local={want}")
    return problems


def zip_pdf_hashes(content: bytes) -> tuple[set[str], str]:
    """(SHA-256 of every PDF in the archive, README.txt text)."""
    archive = zipfile.ZipFile(io.BytesIO(content))
    hashes = {hashlib.sha256(archive.read(n)).hexdigest() for n in archive.namelist() if n.endswith(".pdf")}
    return hashes, archive.read("README.txt").decode()


# --- HTTP checks ------------------------------------------------------------

def check_signed_out(client: httpx.Client, sample_invoice_id: str | None) -> list[Result]:
    paths = list(SIGNED_OUT_API)
    if sample_invoice_id:
        paths.append(f"/api/invoices/{sample_invoice_id}/pdf")
    results = []
    for path in paths:
        status = client.get(path).status_code
        results.append(Result(f"signed out: GET {path}", status == 401, f"HTTP {status}"))
    return results


def check_pages(client: httpx.Client) -> list[Result]:
    results = []
    for path in SIGNED_OUT_PAGES:
        resp = client.get(path)
        location = resp.headers.get("location", "")
        ok = resp.is_redirect and "/login" in location
        results.append(Result(f"signed out: page {path} redirects to /login", ok, f"HTTP {resp.status_code} {location}"))
    return results


def login(client: httpx.Client, username: str, password: str) -> Result:
    status = client.post("/api/auth/login", json={"username": username, "password": password}).status_code
    return Result("login", status == 200, f"HTTP {status}")


def check_invoices(client: httpx.Client, exp: Expected) -> list[Result]:
    resp = client.get("/api/invoices", params={"limit": 500})
    if resp.status_code != 200:
        return [Result("invoices", False, f"HTTP {resp.status_code}")]
    problems = compare_invoices(exp, resp.json()["invoices"])
    results = [Result(f"invoices: {len(exp.invoices)} with identical fields", not problems, "; ".join(problems))]
    if problems:
        return results
    bad = []
    for inv_id, expected_sha in exp.sha256.items():
        pdf = client.get(f"/api/invoices/{inv_id}/pdf")
        if pdf.status_code != 200 or hashlib.sha256(pdf.content).hexdigest() != expected_sha:
            bad.append(f"{exp.invoices[inv_id]['invoice_number'] or inv_id} (HTTP {pdf.status_code})")
    results.append(Result(f"PDFs: {len(exp.sha256)} match their SHA-256", not bad, "; ".join(bad)))
    return results


def check_usage(client: httpx.Client, exp: Expected) -> Result:
    windows = exp.status.windows
    totals = {w.title: exp.status.totals[w.key].locked_total for w in windows.all()}
    name = "Monotributo status: " + ", ".join(f"{title} ARS {total:,.2f}" for title, total in totals.items())
    resp = client.get("/api/monotributo/usage")
    if resp.status_code != 200:
        return Result(name, False, f"HTTP {resp.status_code}")
    diffs = json_differences(status_to_json(exp.status), resp.json())
    return Result(name, not diffs, "differs: " + ", ".join(diffs))


def check_categories(client: httpx.Client, exp: Expected) -> Result:
    resp = client.get("/api/monotributo/categories/current")
    if exp.category_version is None:
        return Result("category table: none locally", resp.status_code == 404, f"HTTP {resp.status_code}")
    if resp.status_code != 200:
        return Result("category table", False, f"HTTP {resp.status_code}")
    body = resp.json()
    got_version = {"name": body["version"]["name"], "valid_from": body["version"]["valid_from"]}
    got_limits = {
        c["category_letter"]: (_decimal(c["annual_income_limit_services"], 2), _decimal(c["annual_income_limit_goods"], 2))
        for c in body["categories"]
    }
    diffs = []
    if got_version != exp.category_version:
        diffs.append(f"version {got_version} != {exp.category_version}")
    if got_limits != exp.category_limits:
        diffs.append("limits differ")
    name = f"category table {exp.category_version['name']} ({len(exp.category_limits)} categories)"
    return Result(name, not diffs, "; ".join(diffs))


def check_exports(client: httpx.Client, exp: Expected) -> list[Result]:
    results = []
    excel = client.get("/api/reports/excel")
    if excel.status_code == 200:
        workbook = load_workbook(io.BytesIO(excel.content))
        problems = excel_summary_differences(exp.status, list(workbook[SUMMARY_SHEET].iter_rows(values_only=True)))
        listed = sum(1 for row in workbook["Invoices"].iter_rows(min_row=2, values_only=True) if row[1])
        if listed != len(exp.export_ids):
            problems.append(f"{listed} invoices listed, expected {len(exp.export_ids)}")
        results.append(Result("Excel report: same windows and invoices", not problems, "; ".join(problems)))
    else:
        results.append(Result("Excel report", False, f"HTTP {excel.status_code}"))

    for name, path, ids in (
        ("accountant ZIP", "/api/reports/zip", exp.export_ids),
        ("full backup", "/api/reports/backup", set(exp.invoices)),
    ):
        resp = client.get(path)
        if resp.status_code != 200:
            results.append(Result(name, False, f"HTTP {resp.status_code}"))
            continue
        hashes, readme = zip_pdf_hashes(resp.content)
        want = {exp.sha256[i] for i in ids}
        problems = []
        if hashes != want:
            problems.append(f"{len(hashes)} PDFs, expected {len(want)} (or different bytes)")
        if "Missing PDFs" in readme:
            problems.append("README lists missing PDFs")
        if path.endswith("backup"):
            backup_ids = {r["id"] for r in json.loads(zipfile.ZipFile(io.BytesIO(resp.content)).read("data/invoices.json"))}
            if backup_ids != set(exp.invoices):
                problems.append("invoices.json differs")
        results.append(Result(f"{name}: {len(want)} PDFs, none missing", not problems, "; ".join(problems)))
    return results


def check_logout(client: httpx.Client) -> Result:
    client.post("/api/auth/logout")
    client.cookies.clear()
    status = client.get("/api/invoices").status_code
    return Result("after logout: GET /api/invoices", status == 401, f"HTTP {status}")


def run_checks(client: httpx.Client, exp: Expected, username: str, password: str) -> list[Result]:
    sample = next(iter(sorted(exp.invoices)), None)
    results = check_signed_out(client, sample) + check_pages(client)
    session = login(client, username, password)
    results.append(session)
    if not session.ok:
        return results
    invoice_results = check_invoices(client, exp)
    results += invoice_results
    if all(r.ok for r in invoice_results):
        results.append(check_usage(client, exp))
        results.append(check_categories(client, exp))
        results += check_exports(client, exp)
    else:
        results.append(Result("usage, categories, exports", False, "skipped: invoices don't match (usage would create the settings row)"))
    results.append(check_logout(client))
    return results


# --- Command line -----------------------------------------------------------

def make_client(url: str) -> httpx.Client:
    headers = {}
    bypass = os.environ.get("VERCEL_AUTOMATION_BYPASS_SECRET")
    if bypass:
        headers[BYPASS_HEADER] = bypass
    return httpx.Client(base_url=url.rstrip("/"), headers=headers, follow_redirects=False, timeout=TIMEOUT_SECONDS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", required=True, help="Deployment URL, e.g. https://tevildo-....vercel.app")
    parser.add_argument("--username", default=settings.tevildo_username, help="Login username (default: local TEVILDO_USERNAME)")
    args = parser.parse_args(argv)
    if not args.url.startswith("https://"):
        print("FAILED: the URL must start with https:// (the session cookie is Secure)", file=sys.stderr)
        return 1

    with engine.connect() as conn:
        exp = load_expected(conn, argentina_today())
    print(f"Local:  {len(exp.invoices)} invoices")
    for window in exp.status.windows.all():
        print(f"        {window.label}: ARS {exp.status.totals[window.key].locked_total:,.2f}")
    print(f"Target: {args.url}")
    try:
        password = getpass.getpass(f"Password for {args.username} on the deployment (input hidden): ")
    except EOFError:
        # No terminal to read from, e.g. Claude Code's "!" prefix or a pipe
        print("\nFAILED: the password prompt needs an interactive terminal; run this in your own shell.", file=sys.stderr)
        return 1

    with make_client(args.url) as client:
        try:
            results = run_checks(client, exp, args.username, password)
        except httpx.HTTPError as exc:
            print(f"FAILED: could not reach the deployment ({type(exc).__name__})", file=sys.stderr)
            return 1

    for r in results:
        print(f"  {'PASS' if r.ok else 'FAIL'}  {r.name}" + (f"  [{r.detail}]" if not r.ok and r.detail else ""))
    failed = [r for r in results if not r.ok]
    print(f"\n{'OK: the deployment matches the local data.' if not failed else f'FAILED: {len(failed)} check(s).'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
