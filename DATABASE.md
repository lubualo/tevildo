# Tevildo – Database Schema

This document describes the **concrete database schema** used by Tevildo.

It focuses on **what exists and how it connects**, not on design rationale.
The database is PostgreSQL 18 (Docker locally, Neon in production); the schema itself is defined by the Alembic migrations.
For the reasoning behind these decisions, see **DATA_MODEL.md**.

---

## 1. Entity–Relationship Diagram

```mermaid
erDiagram
  STORED_FILE ||--|| INVOICE : "stored_file_id"

  MONOTRIBUTO_CATEGORY_VERSION ||--o{ MONOTRIBUTO_CATEGORY_LIMIT : "version_id"
  MONOTRIBUTO_CATEGORY_VERSION ||--o{ INVOICE : "category_version_id"

  INVOICE ||--o{ INVOICE_PARSE_ATTEMPT : "invoice_id"
  INVOICE |o--o| INVOICE : "cancels_invoice_id (credit note → invoice)"

  INVOICE ||--o{ INVOICE_TAG : ""
  TAG ||--o{ INVOICE_TAG : ""

  FX_REFERENCE_RATE

  ARCA_REQUEST_LOG

  ARCA_ACCESS_TICKET

  INVOICE_TEMPLATE ||--o{ ARCA_ISSUANCE : "template_id"
  ARCA_ISSUANCE |o--o| INVOICE : "invoice_id"
```

`fx_reference_rate`, `arca_request_log` and `arca_access_ticket` stand alone: no invoice references them.

---

## 2. Tables

### 2.1 `stored_file`
Metadata for stored PDFs (PDFs are **not** stored in the DB). The bytes live in the configured storage backend (local filesystem or private Vercel Blob); `relative_path` is the storage key, `sha256` is verified on every read.

**Purpose**
- Decouple binary storage from relational data
- Enable integrity checks and deduplication

**Key fields**
- `id` (UUID, TEXT)
- `relative_path` – path relative to app data directory
- `sha256` – integrity + deduplication
- `mime_type` – e.g. `application/pdf`
- `byte_size`
- `created_at`

---

### 2.2 `invoice`
Central business entity.
Represents one issued invoice, or the credit note that cancels one, and its immutable tax snapshot.

**Purpose**
- Reporting
- Monotributo windows: exclusión and recategorización (derived from `issue_date`, `locked_at`, `total_ars`; see DATA_MODEL.md §7)
- Audit-safe persistence

**Key fields**
- Identity & lifecycle: `id`, `status` (`UPLOADED`, `PARSED`, `NEEDS_REVIEW`, or `ISSUED` for one issued through ARCA), `uploaded_at`, `parsed_at`, `locked_at`
- Invoice identity: `invoice_type`, `point_of_sale`, `invoice_number`
- Dates: `issue_date`
- Client snapshot: `client_name`, `client_tax_id`
- Amounts: `currency`, `total_original`, `total_ars`
- FX snapshot: `fx_rate` (`NUMERIC(12,6)`: ARCA's rates carry up to 6 decimals), `fx_date` (the day the rate is from: the issue date for an upload, the day of ARCA's rate for an invoice issued through ARCA), `fx_source` (`ARCA` when issued through ARCA: the rate declared on the invoice)
- `document_kind` – `invoice` (default) or `credit_note` (a nota de crédito). Amounts are positive for both
- `cancels_invoice_id` – credit notes only: the invoice it cancels, in full. Unique: one credit note per invoice
- `arca_environment` – `homologacion` or `produccion` for an invoice issued through ARCA, `NULL` for an uploaded one. Test invoices are not filtered out of the totals
- Relations:
  - `stored_file_id`
  - `category_version_id`

**Notes**
- Once `locked_at` is set, financial fields must be treated as immutable
- FX and ARS totals are snapshots, not recomputed
- A credit note can be locked only when it is linked to a locked invoice of the same type and currency, for the same amount, and is not dated before it (`services/invoice_rules.py`). An invoice that a credit note points at can't be deleted
- How the pair counts in the Monotributo windows: DATA_MODEL.md §7

---

### 2.3 `monotributo_category_version`
Represents a published Monotributo regulation/table.

**Purpose**
- Versioning of category limits
- Auditability across regulatory changes

**Key fields**
- `id` (UUID, TEXT)
- `name` – e.g. "2025-v1", "2025-v2"
- `valid_from` – ISO-8601 date when this version becomes active (ARCA's "Valores de aplicación desde")
- `valid_to` – ISO-8601 date when the next version starts (exclusive; NULL if current)
- `notes` – optional description of regulatory changes
- `created_at`

---

### 2.4 `monotributo_category_limit`
Represents category limits within a given version.

**Purpose**
- Store per-category annual limits and monthly payment amounts
- Avoid duplication of version metadata
- Store all ARCA fields for completeness

**Key fields**
- `id` (UUID, TEXT)
- `version_id` (FK to monotributo_category_version)
- `category_letter` (A, B, C, D, E, F, G, H, I, J, K)
- Income limits:
  - `annual_income_limit_services` – for "Locaciones y prestaciones de servicios"
  - `annual_income_limit_goods` – for "Venta de cosas muebles"
- Physical/consumption limits:
  - `surface_limit_m2` – affected surface area
  - `electricity_limit_kwh` – annual electricity consumption
  - `annual_rent_limit_ars` – annual accrued rent
- Monthly payments (services):
  - `integrated_tax_services`
  - `pension_contribution_services`
  - `social_security_services`
- Monthly payments (goods):
  - `integrated_tax_goods`
  - `pension_contribution_goods`
  - `social_security_goods`
- `created_at`

**Constraints**
- Unique `(version_id, category_letter)`

**Notes**
- For SW developers working abroad, primarily use `annual_income_limit_services`
- All ARCA fields stored for completeness and future flexibility

---

### 2.5 `tag`
Simple tagging system.

**Purpose**
- Flexible grouping and filtering of invoices

**Key fields**
- `id`
- `name`

---

### 2.6 `invoice_tag`
Join table between invoices and tags.

**Purpose**
- Many-to-many relationship

**Key fields**
- `invoice_id`
- `tag_id`

---

### 2.7 `invoice_parse_attempt`
Audit trail of parsing attempts.

**Purpose**
- Debugging parser behavior
- Human-in-the-loop review
- Transparency and explainability

**Key fields**
- `id`
- `invoice_id`
- `created_at`
- `parser_name`
- `confidence`
- `warnings`
- `extracted_json`

---

### 2.8 `user_settings`
The single user's preferences (one row).

**Key fields**
- `id`
- `company_name`
- `current_category` – A–K, or NULL
- `income_type` – `services` or `goods` (which limit column applies)
- `activity_start_date` – ISO-8601 start of the Monotributo activity, or NULL (12+ months); used to annualize recategorizations
- `issuer_address`, `gross_income_id` – domicilio comercial and ingresos brutos, printed on issued invoices (NULL until set)
- `created_at`, `updated_at`

---

### 2.9 `fx_reference_rate`
Dólar MEP quotes behind the US$ figures shown next to ARS amounts (display only; see DATA_MODEL.md §11). Append-only: a new quote is a new row, nothing is updated or deleted.

**Key fields**
- `id`
- `kind` – `MEP`
- `source` – `dolarapi` or `argentinadatos` (`e2e-fixture` in the e2e database)
- `quoted_at` – when the provider quoted it (naive UTC; daily quotes are dated at 00:00 in Argentina)
- `buy`, `sell` – ARS per USD, `NUMERIC(14,4)`; US$ figures use `sell`
- `fetched_at` – when Tevildo fetched it (naive UTC)

Unique on (`source`, `kind`, `quoted_at`): the same quote is stored once.

---

### 2.10 `arca_request_log`
Every call made to ARCA's web services, with its answer or its failure. Append-only: one row per call, nothing is updated or deleted.

**Key fields**
- `id`
- `environment` – `homologacion` or `produccion`
- `service` – `wsaa`, `wsfe` or `wsfex`
- `operation` – e.g. `FEDummy`
- `url`
- `requested_at` (naive UTC), `duration_ms`
- `outcome` – `answered`, `http_error`, `timeout`, `tls_error` or `connection_error`
- `http_status` – NULL when there was no answer
- `request_body`, `response_body` – stored after redaction: no access tokens, signatures or signed login requests

---

### 2.11 `arca_access_ticket`
The access ticket ARCA's login gave for each service. A cache, not a record: one row per environment and service, replaced by each new ticket (the logins are in `arca_request_log`). It holds live credentials for up to 12 hours, stored unencrypted for now (revisit in Phase 9), and is never copied between databases.

**Key fields**
- `id`
- `environment` – `homologacion` or `produccion`
- `service` – `wsfe` or `wsfex`
- `certificate_sha256` – the certificate it was obtained with; another certificate needs its own ticket
- `token`, `sign` – what the invoice services ask for
- `generated_at`, `expires_at` – as ARCA dated them (naive UTC)

Unique on (`environment`, `service`).

---

### 2.12 `invoice_template`
What a recurring invoice looks like (Phase 8). Configuration, not a record: editable, and each issued invoice keeps its own copy of what was sent. Archived (`archived_at`) instead of deleted.

**Key fields**
- `id`, `name`
- `invoice_type` – `E` (WSFEXv1) or `C` (WSFEv1); `point_of_sale`
- Client: `client_name`, `client_address`; for E `client_country` (ARCA destination code), `client_tax_id`, `language`; for C `doc_type`, `doc_number`, `iva_condition` (ARCA codes, `services/arca/codes.json`)
- `currency` – `USD` for E, `ARS` for C
- `description`, `amount` (optional default, `NUMERIC(12,2)`), `payment_days`, `service_period` (`previous_month` / `current_month`)
- `created_at`, `updated_at`, `archived_at` (naive UTC)

No exchange rate: it is chosen when issuing.

---

### 2.13 `arca_issuance`
Every attempt to issue an invoice or a credit note through ARCA (Phase 8, step 8.5), written **before** the request is sent ("about to issue number N") and never deleted. The protocol is in ARCHITECTURE.md ("Issuing an invoice", "Credit notes").

**Key fields**
- `id`, `environment`, `invoice_type` (`E` / `C`), `point_of_sale`, `number` (`BIGINT`)
- `document_kind` – `invoice` (default) or `credit_note`; each kind has its own number sequence per type and punto de venta
- `cancels_issuance_id` – credit notes only, and always: the issuance of the invoice it cancels (FK to this table)
- `request_id` – the WSFEX request Id (`BIGINT`), E only; never reused, one sequence for invoices and credit notes
- `template_id` – the template it came from
- `request_json` – `{"arca": the exact fields sent, without the credentials, "printed": what the PDF shows, "rate_date": the day ARCA's rate is from (E), else null}`; a credit note's rate and `rate_date` are its invoice's
- `state` – `pending` (recorded, maybe sent), `authorized`, `rejected`, `unknown` (sent, answer unknown), `conflict` (ARCA has something else under this number), `not_issued`
- `cae`, `cae_due_date` (ISO date)
- `arca_result_json` – ARCA's answer and observations, plus every later check (`resolutions`) and every read-back of the authorized invoice (`verifications`: when, `verified` / `mismatch` / `failed`, the differences, what ARCA showed; the last one ARCA answered is the one that stands)
- `error_code`, `error_message`, `resolution_note` (why a person dismissed a conflict)
- `invoice_id` – the `invoice` row it created (an invoice, or a credit note linked to the cancelled invoice), once authorized and its PDF stored
- `created_at`, `sent_at`, `resolved_at` (naive UTC)

---

## 3. Indexes & Constraints (high-level)

- Index on `invoice.issue_date` for time-based reports
- Index on `invoice.status` for workflow UI
- Unique constraint on invoice identity fields when present
- Foreign keys enforced by Postgres (no database-level cascades; deleting an invoice removes its parse attempts through a SQLAlchemy relationship cascade)
- `CHECK` constraints on enumerated settings (`valid_category`, `valid_income_type`)
- Index on `arca_request_log.requested_at`
- Unique `uq_arca_access_ticket_service` on `arca_access_ticket` (`environment`, `service`)
- Unique `uq_fx_reference_quote` on `fx_reference_rate` (`source`, `kind`, `quoted_at`)
- Unique `uq_invoice_template_active_name` on `invoice_template` (`name`) where `archived_at IS NULL`; `CHECK`s on its type, currency per type, punto de venta, amount, payment days and service period
- `arca_issuance`: unique `uq_arca_issuance_unresolved_kind` (`environment`, `invoice_type`, `point_of_sale`, `document_kind`) where `state` is `pending`, `unknown` or `conflict` (one unresolved issuance blocks its sequence); unique `uq_arca_issuance_authorized_kind_number` (+ `number`) where `state = 'authorized'`; unique `uq_arca_issuance_cancels_issuance` (`cancels_issuance_id`) where `state` is `pending`, `unknown`, `conflict` or `authorized` (one live credit note per invoice); unique `uq_arca_issuance_request_id` (`environment`, `request_id`); unique `invoice_id`; `CHECK`s on state, type, kind, environment, number, `request_id` only and always for E, `cancels_issuance_id` only and always for a credit note (and never itself), and `invoice_id` only when authorized
- `CHECK` `valid_invoice_arca_environment` on `invoice.arca_environment`
- Credit notes: unique `uq_invoice_cancels_invoice_id` on `invoice.cancels_invoice_id`; foreign key `fk_invoice_cancels_invoice` (invoice → invoice); `CHECK`s `valid_invoice_document_kind`, `valid_invoice_cancels_kind` (only a credit note has the link) and `valid_invoice_cancels_other` (never itself)

---

## 4. Related documents

- **DATA_MODEL.md** – design rationale and tradeoffs
- **ARCHITECTURE.md** – overall system architecture
- **MIGRATIONS.md** – schema evolution strategy

---

This file is intentionally **descriptive and mechanical**.
All reasoning and philosophy live in `DATA_MODEL.md`.

