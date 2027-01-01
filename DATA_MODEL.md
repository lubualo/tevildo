# Tevildo – Data Model & Database Design

This document explains the **data model decisions** and **auditability principles** behind Tevildo’s database.

Tevildo started on SQLite and now runs on **PostgreSQL** (Docker locally, Neon in production). The conventions below were chosen under SQLite's constraints and deliberately kept on Postgres: they are portable, readable, and changing them would mean rewriting audited history. Each section notes how the convention looks on Postgres today.

It is meant to be shared with:
- future contributors
- AI agents
- your future self (when asking “why did I do it this way?”)

---

## 1. What is a MIME type?

A **MIME type** (Multipurpose Internet Mail Extensions) is a standardized string that describes the type of a file or payload.

Examples:
- `application/pdf` → PDF document
- `image/png` → PNG image
- `text/plain` → plain text
- `application/json` → JSON data

### Why we store it
In Tevildo, files (invoices) are stored **outside the database** (local filesystem in dev, private Vercel Blob in production). We store the MIME type so that:
- the UI knows how to display or handle the file
- the app doesn’t rely on file extensions (which can be wrong)
- future exports or integrations know what the content actually is

---

## 2. Dates as TEXT instead of DATE

### SQLite reality check
SQLite **does not have a real DATE or TIMESTAMP type**.

It only supports these storage classes:
- `NULL`
- `INTEGER`
- `REAL`
- `TEXT`
- `BLOB`

Keywords like `DATE`, `DATETIME`, or `BOOLEAN` are **type affinities**, not true types with validation.

### Our choice: ISO-8601 TEXT
We store dates and timestamps as **ISO-8601 strings in TEXT columns**:

- Dates: `YYYY-MM-DD`
- Timestamps: `YYYY-MM-DDTHH:MM:SSZ`

Example:
```text
2025-12-20
2025-12-20T14:30:00Z
```

### Why this is good
- Human-readable (great for debugging)
- Sorts correctly as strings
- Portable to Postgres/MySQL later
- Works cleanly with SQL functions

Validation is enforced via:
- application code (Pydantic validates real calendar dates at the API boundary)
- `CHECK` constraints where appropriate

### On Postgres today
- **Business dates** (`issue_date`, `fx_date`, `valid_from`, `valid_to`) stay ISO `YYYY-MM-DD` strings (`VARCHAR`). They compare and sort correctly as strings, and the stored value is exactly what the user confirmed.
- **Timestamps** (`uploaded_at`, `locked_at`, `created_at`) are `TIMESTAMP` without time zone, always in UTC: the engine sets the connection's `timezone` to `UTC`.

---

## 3. IDs as UUIDs

SQLite has **no native UUID/GUID type**.

### Options
- `TEXT` UUID (e.g. `550e8400-e29b-41d4-a716-446655440000`)
- `BLOB(16)` UUID (compact but annoying to debug)

### Our choice
We use **UUID v4 stored as TEXT**:
- easy to read
- easy to generate (`uuid4()`)
- no central ID coordination

Every table uses a string primary key (`TEXT` on SQLite, `VARCHAR` on Postgres):
```sql
id VARCHAR PRIMARY KEY
```

Postgres has a native `UUID` type, but switching would rewrite every key and foreign key for no functional gain, so IDs stay strings.

with the convention:
> All IDs are UUID strings

---

## 4. Booleans as INTEGER

SQLite does not have a real `BOOLEAN` type.

### Convention
- `0` → false
- `1` → true

We store booleans as:
```sql
INTEGER NOT NULL DEFAULT 0
CHECK (column IN (0,1))
```

ORMs (SQLAlchemy) will map this cleanly to `bool` in Python.

### On Postgres today
The current schema has no boolean columns. New ones should use SQLAlchemy's `Boolean`, which is a native `BOOLEAN` on Postgres; the `0/1` convention only matters for the SQLite era.

---

## 5. Why two Monotributo tables?

We split Monotributo data into **versions** and **limits** for correctness and auditability.

### `monotributo_category_version`
Represents a **published regulation/table version**.

It answers:
- Which official table is this?
- When does it apply?

Example:
- `id = uuid-123`
- `name = "2025-v1"`
- `valid_from = 2025-08-01`
- `valid_to = NULL`
- `notes = "Valores de aplicación desde 1/08/2025 - ARCA"`

This is **metadata**.

`valid_from` comes from ARCA's page ("Valores de aplicación desde …"). A new version is created only when the **limits** change; the previous version's `valid_to` is set to the new `valid_from`, and an ARCA table that would start on or before the current one is refused. The table in force on a date is the version with the latest `valid_from` on or before it.

Versions saved before Phase 6.5 took their **fetch date** as `valid_from` (the scraper looked for "Vigente desde", which ARCA no longer writes): locally `2025-v2` (2026-06-30) repeats `2025-v1`'s limits, `2025-v3` starts 2026-08-03 instead of 2026-08-01, and `2025-v4`/`2025-v5` repeat `2025-v3`. Versions are immutable, so they stay; the only effect is that 2026-08-01 and 2026-08-02 resolve to the February table, and no invoice falls on those days.

---

### `monotributo_category_limit`
Represents the **actual category limits inside a version**.

It answers:
- What is the annual ARS limit for category A, B, C… in this version?
- What are the monthly payment amounts for services vs goods?

Example rows (simplified):
- `(uuid-123, 'A', services: 8_992_597.87, goods: 8_992_597.87, ...)`
- `(uuid-123, 'B', services: 13_175_201.52, goods: 13_175_201.52, ...)`

This avoids:
- duplicating validity dates per category
- accidental inconsistencies

**Note:** Stores both "Locaciones y prestaciones de servicios" (services) and "Venta de cosas muebles" (goods) limits, plus all other ARCA fields for completeness.

---

## 6. Snapshot philosophy (very important)

Tevildo is designed to be **audit-safe**.

That means:

### Invoices are snapshots
Once an invoice is **locked**:
- amounts do not change
- FX rate does not change
- category tables do not retroactively affect it

This is why invoices store:
- `total_ars`
- `fx_rate`, `fx_date`, `fx_source` (for an invoice issued through ARCA: the rate declared to ARCA, `NUMERIC(12,6)` so all its decimals fit, and `fx_source = ARCA`)
- `category_version_id` (not set in practice: the table is looked up by issue date, see section 7)

Even if regulations or FX providers change later, **historic reports remain correct**.

The US$ figures of the ARS/US$ switch are not part of this snapshot: see section 11.

An invoice issued through ARCA (Phase 8) is created already locked, from what ARCA authorized. Its `arca_issuance` row keeps the exact request and answer, so the invoice and its PDF can be explained and rebuilt. Test invoices (`arca_environment = homologacion`) count in the totals like any other: real data lives only in production.

`fx_date` is the day the rate belongs to. An uploaded invoice has the issue date there. An invoice issued through ARCA has the day ARCA's rate is from: the last day with a rate before the issue date (WSFEXv1 rule 2053), usually the business day before. The four test invoices issued on 2026-12-31, before this was stored, keep their issue date: locked rows are not rewritten.

### Credit notes are documents, not edits
A locked invoice is never changed or removed, also when the sale behind it is cancelled. The cancellation is its own document: a nota de crédito, stored as a row of `invoice` with `document_kind = 'credit_note'` and `cancels_invoice_id` pointing at the invoice (one credit note per invoice, in full: same type, same currency, same amount in the document's currency, dated on or after the invoice). It has its own PDF, its own lock and its own FX snapshot, and its amounts are positive: the kind says which way it counts. The invoice stays locked and visible, shown as "Anulada" once its credit note is locked. How the pair counts is in section 7.

A credit note is uploaded as a PDF (made on ARCA's website) or, for an invoice Tevildo issued, issued through ARCA by Tevildo. The second kind is created already locked, like an issued invoice, and copies its invoice's FX snapshot (`fx_rate`, `fx_date`, `fx_source = ARCA`): ARCA requires the invoice's own rate on its credit note. Its `arca_issuance` row points at the invoice's (`cancels_issuance_id`), so both documents and their link can be explained from what was sent.

---

## 7. Monotributo windows (derived, never stored)

The Annex of Ley 24.977 uses two windows. Tevildo computes both, in one place (`services/windows.py`, rules in `services/monotributo_status.py`), and every consumer uses them: the dashboard, the Excel and accountant ZIP, `copy_data` and `verify_deployment`. Windows only read invoice snapshots; nothing is written back.

| Window | Rule | Dates (on 2026-12-13) |
|---|---|---|
| Exclusión (art. 20 a) | The 12 full calendar months before the month of each new income, plus that month up to the income (the most pessimistic reading, see below), against the **category K** limit of the table in force that day. Exceeding it excludes from the day it happens (art. 21). | 2025-12-01 → 2026-12-13 |
| Recategorización en curso (art. 9) | The 12 calendar months ending at this semester's close (June 30 / December 31), due by August 5 / February 5. | 2026-01-01 → 2026-12-31 |
| Última recategorización | The most recently closed semester. | 2025-07-01 → 2026-06-30 |

- **Locked invoices only** make up a window's total; unlocked invoices inside it are reported as **pending** (count and amount), never added.
- **Credit notes** (`window_totals`, the one place): an invoice does not count in a window that also contains its **locked** credit note; a credit note never counts by itself (it is neither income nor pending); an unlocked credit note cancels nothing. Each window reports how many invoices were cancelled this way (`cancelled_count`). See decision 5 for why, and for what it means at a window's edge.
- **Decimal** end to end: totals, percentages and headroom; the API sends money as decimal strings.
- **Argentina's date** (`America/Argentina/Buenos_Aires`) decides "today", not the server's UTC clock.
- **Annualization** (art. 12, ARCA FAQ 139425): with `user_settings.activity_start_date` set and fewer than 12 months of activity, a recategorization applies only after a full calendar semester (activity since that semester's January 1 / July 1), and the total is annualized as total ÷ months × 12, counting the start month whole. Annualized over K stays in K (FAQ 1256010).
- **Alerts:** only the exclusion window raises warning (≥ 70 % of K) or danger (≥ 90 %, or an invoice inside the window whose rolling total exceeded the K of the table in force at its issue date; an older breach stays visible as the historical peak). Being over your own category mid-semester is information for the next recategorization (projected category, headroom), never an alert.
- **Headroom** is the ARS that can still be invoiced in the window before a limit is passed (scaled by months ÷ 12 when annualized), rounded down.

**Decisions and open points** (user, 2026-12-14):
1. **Rolling window edges: the most pessimistic reading.** No official text fixes them. The law says "últimos doce (12) meses inmediatos anteriores a la obtención de cada nuevo ingreso bruto -incluido este último-"; ARCA's FAQ says "sumándolo a lo que haya recibido en los 12 meses anteriores"; analysts (iProfesional / Tributum, 2026-01-16) read it as the current month plus the 11 before it. Tevildo counts the 12 full calendar months before the income's month plus that month up to the income, which contains every other reading (date to date, current month plus 11), so it never shows less than ARCA could count. Tested in `tests/test_windows.py`.
2. **Recategorization table: the one in force on the recategorization date** (February 5 / August 5), as the user expected and as the same analysts describe ("la tabla vigente desde febrero a julio de 2026 se deberá utilizar a los fines de la recategorización que se realizará el 5 de febrero"). For the semester in progress, today's table is used until the next one is published.
3. *Open:* income is dated by `issue_date`. The regime counts income when it accrues (devengado, Decreto 1/2010 per secondary sources). They differ only when an invoice is issued in a different month from the work it bills; it matters at semester edges (an invoice on July 1 for June's work).
4. **Annualization counts the start month as a whole month**, as in ARCA's own example (FAQ 139425: activity from May 2021 → May–December ÷ 8 × 12).
5. **Credit notes: a cancelled sale stops counting only where its credit note is inside the same window** (decided 2026-12-31, *not confirmed by the accountant*). The law excludes from gross income the sales "que hubieran sido dejadas sin efecto" (art. 3) but no official text says in which period. Two readings: the sale drops out of every period, as if it never happened; or it stays in the periods that closed before the credit note and is netted from the credit note's date on. Tevildo takes the one that never shows less than ARCA could count: a window that holds both the invoice and its credit note leaves the invoice out, and a window that ends before the credit note still counts it. What follows from that:
   - Today's rolling total and a semester that holds both documents: the sale is out, under either reading.
   - A recategorization window that closed before the credit note was issued (invoice in June, credit note in July, the window to June 30): the invoice still counts there.
   - The exclusion history judges every income on its own date, so a sale that passed K and was cancelled days later still shows as a breach on that date (the historical peak), although today's total no longer has it.
   - A credit note whose invoice already left the window subtracts nothing from it.
   Only full cancellations are recorded; a partial credit note is refused. Tested in `tests/test_windows.py`, `tests/test_monotributo_status.py` and `tests/test_credit_notes.py`. If the accountant reads it the other way, the change is in `window_totals` alone.

*Also open:* for exclusion, Tevildo compares against K of the table in force on the day (today for the status, the issue date for the history). The same analysts write both "la tabla vigente al mes en curso" and that with two tables in the window "se considerará el tope en el mismo mes de cada una de ellas", and their own example uses a single table.

Sources: Annex of Ley 24.977, arts. 3, 9, 12, 20 a), 21 (text per Leyes 26.565, 27.430 and 27.743; AFIP legal library); ARCA's exclusion and category pages; ARCA ABC FAQs 137860, 138012, 139264, 139425, 1256010 (checked 2026-12-13); iProfesional, "Tabla del Monotributo que aplica ARCA para exclusiones en 2026" (2026-01-16, secondary).

---

## 8. Audit trail for parsing

### `invoice_parse_attempt`
Every parsing attempt is stored instead of overwritten.

This allows:
- debugging bad parses
- explaining *why* something was flagged for review
- future parser improvements

Typical stored data:
- parser name
- confidence score
- warnings
- raw extracted JSON

This aligns with a **human-in-the-loop** workflow:
> automation assists, humans confirm

---

## 9. Migrations (industry-style)

Even though Tevildo is single-user, **migrations are mandatory**: one Alembic chain builds the dev, test and production databases (see `MIGRATIONS.md`).

### Why
- schema evolution without breaking user data
- reproducible environments
- safer upgrades

### Tooling choice
- **SQLAlchemy** for models
- **Alembic** for migrations

Approach:
- autogenerate migrations for speed
- review/edit before committing

This gives us the best of both worlds:
- productivity
- correctness

---

## 10. Design principles summary

- Portable conventions (born on SQLite, kept on Postgres)
- Auditability > convenience
- Snapshots over recomputation
- Human-readable data where possible
- Industry-grade migrations

Tevildo’s DB is intentionally **boring, explicit, and conservative** — exactly what you want for tax-related data.

---

## 11. US$ reference amounts (display only)

The user thinks in dollars, so the Resumen and Categorías pages can show every amount in US$. That figure is a **reference, not a record** (decided by the user, 2026-12-14):

- US$ = ARS ÷ the latest stored **dólar MEP** quote (`sell`), the same quote for every figure on the page, so totals, limits and headroom stay comparable. Percentages don't change. Monthly equivalents of annual limits are the annual figure ÷ 12, also an approximation.
- It never feeds invoices (each keeps its own `fx_rate`), the Monotributo windows, the alerts or the exports. ARCA's calculations are always in pesos.
- Quotes come from community APIs (dolarapi.com, ArgentinaDatos as fallback); BCRA's own API was unreachable when this was built. Each quote used is stored append-only in `fx_reference_rate`, so any US$ figure can be traced to its quote, and the last stored quote keeps working (shown as stale) while both providers are down.
- The UI always shows the quote and its date next to the switch.
