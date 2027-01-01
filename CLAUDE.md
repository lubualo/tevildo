# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Tevildo** is a personal, single-user application for tracking invoicing and income for Argentine *Monotributo* taxpayers. It helps prevent category overruns by maintaining an auditable record of invoices, exchange rates, and accumulated income.

It runs fully locally with Docker, and the same code deploys to free cloud hosting (Vercel + Neon + Vercel Blob); `DEPLOY.md` is the deployment runbook.

**Critical Design Principle:** Auditability over automation. Every invoice preserves the exact exchange rate used, and historical data must remain immutable and explainable.

## Tech Stack

- **Backend:** FastAPI (Python 3.14) + PostgreSQL 18 (psycopg 3) + SQLAlchemy 2.1 + Alembic
- **Frontend:** Next.js 16 (App Router, `proxy.ts`) + React 19 + shadcn/ui + Tailwind 4, Node 26
- **Storage:** invoice PDFs behind a `Storage` interface: local filesystem (dev) or private Vercel Blob (prod)
- **Processing:** pdfplumber (parsing), openpyxl (Excel), requests + BeautifulSoup (ARCA category table)
- **Local runtime:** Docker Compose (postgres, migrate, backend, frontend)
- **Production target:** Vercel Hobby (Next.js + FastAPI as Python functions, region `gru1`, one domain), Neon Postgres, Vercel Blob

Runtime versions are capped by what production supports: Python 3.14 (Vercel's newest), Postgres 18 (Neon's default), Node 26 (`engines` in `frontend/package.json`).

## Development Commands

### Quick Start

**First time setup:**
```bash
make auth-setup  # Prompts for a password; paste the printed lines into backend/.env
make up          # Starts postgres, runs migrations, starts backend + frontend
```

Then open http://localhost:3000 and sign in. Use the Monotributo page's "Load categories from ARCA" button once on a fresh database.

- http://localhost:3000 - the app (the only URL the browser needs)
- http://localhost:8000/health - backend health check
- http://localhost:8000/docs - API docs (only when `DEBUG=True`)

### Everyday commands

```bash
make help        # Show all available commands
make up          # Start all services (with build); migrations run first
make down        # Stop services
make logs        # View logs (follow mode)
make shell       # Open bash shell in backend container

# Database
make migration msg="describe change"  # Generate new migration
make migrate                          # Apply pending migrations
make seed                             # Fill an empty local database: Ajustes, categories, two test templates
make db-shell                         # psql into the dev database
make db-reset                         # Drop + recreate schema, migrate (destructive!)
make copy-sqlite                      # One-time copy of legacy backend/data/app.db into Postgres
make copy-data args="--dry-run"       # Pre-flight for copying local data + PDFs to a deployment (DEPLOY.md)
make verify-prod url=https://...      # Compare a deployment with the local data over HTTPS

# ARCA certificate (DEPLOY.md, "ARCA certificates"); files go to backend/data/arca/
make arca-cert name=tevildolocal         # Create the key and the request for WSASS
make arca-cert-finish name=tevildolocal  # Save the certificate WSASS gave

# Tests
make test                 # pytest against the tevildo_test database
make test args="-k auth"  # extra pytest args
make e2e                  # Playwright on an isolated stack (tevildo_e2e database)
```

**Without Make:**
```bash
docker compose up --build
docker compose run --rm migrate
docker compose exec backend alembic revision --autogenerate -m "describe change"
docker compose exec backend pytest
```

### Configuration (environment variables)

Set in `backend/.env` (gitignored, see `backend/.env.example`) or in Vercel project settings. Never commit real values.

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Postgres URL (compose sets it for dev). On Vercel, Neon's pooled URL; `postgres://` and `postgresql://` are accepted |
| `DATABASE_URL_UNPOOLED` | Neon's direct URL, used by migrations and the data copy (Vercel only; unset locally) |
| `TEST_DATABASE_URL` | Database the pytest suite drops and recreates (compose: `tevildo_test`) |
| `STORAGE_BACKEND` | `local` (default) or `blob` |
| `TEVILDO_DATA_DIR` | Root for local storage (`/app/data` in Docker) |
| `BLOB_READ_WRITE_TOKEN` | Vercel Blob token of the environment's store (only with `STORAGE_BACKEND=blob`; OIDC via `VERCEL_OIDC_TOKEN` + `BLOB_STORE_ID` also works) |
| `TEVILDO_USERNAME`, `TEVILDO_PASSWORD_HASH`, `SESSION_SECRET` | Single-user login; generate with `make auth-setup` |
| `SESSION_TTL_HOURS` | Session lifetime, default 12 |
| `COOKIE_SECURE` | Default `true`; only the e2e stack turns it off |
| `FX_FETCH_ENABLED` | Default `true`: fetch the dólar MEP for the ARS/US$ switch. Tests and the e2e stack turn it off (no network) |
| `ARCA_ENABLED` | Default `true`: allow calls to ARCA's web services. Tests and the e2e stack turn it off (no network) |
| `ARCA_CUIT`, `ARCA_CERT_B64`, `ARCA_KEY_B64` | Certificate and key to log in to ARCA's test environment; local and Vercel Preview only, none in Production until Phase 9. Optional: without them Ajustes says "Sin configurar" |
| `DEBUG` | Dev only: reload, API docs, tracebacks. Must be off in production |

The backend refuses to start if the login variables are missing or invalid.

### Data locations (dev)

- Postgres data: Docker volume `postgres-data` (port `127.0.0.1:5433` on the host)
- Databases: `tevildo` (dev), `tevildo_test` (pytest), `tevildo_e2e` (Playwright)
- Invoice PDFs (local storage): `backend/data/invoices/YYYY/MM/<uuid>.pdf`
- `backend/data/app.db`: legacy SQLite database, only read by `make copy-sqlite`

## Architecture Essentials

### Request path

The browser only talks to the Next.js origin. `/api/*` is proxied to FastAPI by a Next rewrite in dev (`BACKEND_URL`), and served by the FastAPI function on the same domain in production. No CORS. The session cookie (`tevildo_session`) is httpOnly, Secure, SameSite=Lax.

- `frontend/proxy.ts` only redirects to `/login` when the cookie is absent; the backend verifies it.
- Every API route requires a session (`Depends(require_session)`) except `/`, `/health`, `POST /api/auth/login` and `POST /api/auth/logout`. `tests/test_auth.py` enforces this for every route.
- `frontend/lib/api.ts` (`apiFetch`) sends relative requests and redirects to `/login` on 401.

### Invoice Lifecycle States

1. `UPLOADED` - PDF received, no parsing yet
2. `PARSED` - Successfully parsed by automated system
3. `NEEDS_REVIEW` - Parsing ambiguous or missing fields, requires manual review
4. `ISSUED` - Issued through ARCA by Tevildo (Phase 8): created already locked, `fx_source = "ARCA"`, `arca_environment` set. The UI: `/invoices/issue` (template → preview → confirm), `/invoices/issuances` (every attempt and its outcome)

Locking (`locked_at`) is separate from status and is irreversible: a locked invoice can't be updated or deleted. Only complete invoices can be locked (`services/invoice_rules.py`: issue date, type, number, currency, ARS total; plus original total and FX rate for foreign currency). API responses expose `missing_lock_fields` so the UI shows the same rule.

A cancelled sale is never edited or deleted: its nota de crédito is a second row of `invoice` (`document_kind = 'credit_note'`, `cancels_invoice_id`), locked against its locked invoice (same type, currency and full amount). It is uploaded as a PDF, or, for an invoice Tevildo issued, issued through ARCA ("Anular con nota de crédito", `/invoices/issuances/[id]/cancel`). The invoice then shows as "Anulada" (step 8.5; ARCHITECTURE.md "Credit notes").

### Data Model Critical Concepts

**Snapshot Philosophy (VERY IMPORTANT):**
- Once an invoice is locked (`locked_at` is set), financial fields are **immutable**
- Exchange rates (`fx_rate`, `fx_date`, `fx_source`) are stored per invoice, never recomputed
- Category versions are versioned by validity period; invoices reference the version active at issue time
- This ensures audit-safe historical reports that never change when regulations or FX rates change

**Database Design Conventions:**
- All IDs are UUID v4 strings (`VARCHAR`)
- Business dates are ISO-8601 strings `YYYY-MM-DD` (`issue_date`, `fx_date`, `valid_from`)
- Timestamps (`uploaded_at`, `locked_at`, `created_at`) are naive UTC; the engine pins the session timezone to UTC
- Money and rates are `NUMERIC` (exact), never float in the database

### Key Services

- `services/pdf_parser.py` - Extracts structured data from invoice PDFs (best-effort, not authoritative); takes bytes or a path
- `services/storage.py` - `Storage` protocol with `LocalStorage` and `BlobStorage`; write-once objects, SHA-256 verified on every read (`read_verified`)
- `services/arca_scraper.py` - Parses ARCA's public Monotributo category table
- `services/windows.py` - The Monotributo windows (exclusión: rolling 12 months; recategorización: closed semesters), Argentina's date, and the credit-note rule (`window_totals`: an invoice doesn't count in a window that also holds its locked credit note); every report gets its windows and totals here
- `services/monotributo_status.py` - Windows judged against the category tables (exclusion vs K, projected category, annualization, headroom); used by the usage endpoint, exports, `copy_data` and `verify_deployment`
- `services/excel_report.py`, `services/zip_export.py` - Accountant exports
- `services/fx_reference.py` - Dólar MEP quote for showing amounts in US$ (dolarapi.com, ArgentinaDatos fallback), stored append-only in `fx_reference_rate`. **Display only**: never feeds invoices, windows or exports (DATA_MODEL.md §11)
- `services/arca/` - ARCA web services: `transport.py` (endpoints, ARCA-only TLS context, timeouts), `request_log.py` (every call appended to `arca_request_log`, secrets redacted), `health.py` (connection checks without a certificate), `credentials.py` (certificate + key, checked together), `soap.py` (zeep over `transport.py`, WSDLs in `wsdl/`), `wsaa.py` (signed login), `tickets.py` (the current access ticket, one login at a time), `wsfe.py` / `wsfex.py` (Factura C / E and their notas de crédito: build, send, judge, find, ARCA's rate), `authorization.py` (authorized / rejected / unknown), `environment.py` (`ACTIVE_ENVIRONMENT`; PRODUCCION refused), `issuance.py` (preview, issue, resolve, dismiss, complete, verify: the read-back of an authorized invoice; protocol in ARCHITECTURE.md "Issuing an invoice"), `credit_note.py` (the nota de crédito of an issued invoice: preview and issue on the same protocol, its own number sequence, one per invoice), `last_numbers.py`, `codes.py` (ARCA's code lists, kept in `codes.json`). Homologación only
- `services/issue_check.py` - Monotributo check before issuing (rolling total with the new invoice vs K, projected category, what is left of each; for a credit note, the totals without the invoice it cancels)
- `services/invoice_pdf.py` - PDF of an issued invoice or credit note (reportlab, deterministic, IBM Plex Sans from `services/fonts/`) with ARCA's QR code
- `services/templates.py` - Invoice template rules (which client fields E and C need); templates are archived, never deleted
- `app/auth.py` - Credential check (argon2), signed session cookie (itsdangerous)

### Monotributo Logic

- Category tables (`monotributo_category_version`) are **immutable once created**
- New regulatory changes create new versions, never modify existing ones
- Calculations always reference the invoice issue date and the category table valid at that time
- Two windows (DATA_MODEL.md §7): exclusión (rolling, against category K: the only warning/danger) and recategorización (12 closed months at each June 30 / December 31: projected category, information only). Locked invoices make the totals; unlocked ones are pending. Window edges, and the period in which a cancelled sale stops counting, are unconfirmed pending the accountant
- Split into two tables:
  - `monotributo_category_version` - version metadata (name, validity period)
  - `monotributo_category_limit` - actual limits per category within a version
- Seeding is explicit (no boot-time network calls): the UI button / `POST /api/monotributo/categories/update`, `python -m scripts.seed_monotributo_from_arca`, or `make seed` (local only: also Ajustes and two test templates, made-up unless `backend/data/seed.local.json` has your own)

## Database Migrations

**Non-Negotiable Rules:**
1. All schema changes go through Alembic migrations
2. Never edit a committed migration
3. No manual `ALTER TABLE` on user databases
4. Backward compatibility preferred over rewrites
5. Migrations must preserve audit-safety

Migrations are an explicit step, never run at app start (serverless functions must not migrate on boot). Locally the one-shot `migrate` compose service runs them before the backend starts; on Vercel the backend's build step (`scripts/vercel_build.py`) runs them against that environment's Neon branch, and a failure aborts the deploy. Every migration must stay backward compatible with the previous release (the schema changes before the code, and a Vercel rollback doesn't undo it). The committed chain predates Postgres and was written for SQLite (batch operations); it runs unchanged on Postgres, and `tests/test_migrations.py` checks that head matches the models.

**Workflow:**
1. Modify SQLAlchemy models in `backend/app/models/`
2. Generate: `make migration msg="description"`
3. **Manually review** generated operations
4. Apply: `make migrate`
5. `make test` (includes the no-drift check), then commit the migration file

See `MIGRATIONS.md` for details.

## Code Structure

```
tevildo/
├── frontend/                 # Next.js + shadcn/ui
│   ├── app/                  # Pages (App Router), incl. /login
│   ├── components/           # UI components (shadcn in components/ui)
│   ├── hooks/                # Client hooks (media queries)
│   ├── lib/api.ts            # apiFetch, loadJson, error helpers
│   ├── proxy.ts              # Redirect to /login without a session cookie
│   └── e2e/                  # Playwright specs (make e2e)
├── backend/
│   ├── app/
│   │   ├── api/              # FastAPI routers (arca, auth, fx, invoices, issuance, monotributo, reports, settings, templates)
│   │   ├── models/           # SQLAlchemy ORM models
│   │   ├── services/         # Parsing, storage, ARCA, exports
│   │   ├── auth.py           # Session + credential logic
│   │   ├── database.py       # Engine/session factory
│   │   ├── settings.py       # Configuration (pydantic-settings)
│   │   └── main.py           # FastAPI app, middleware, error handlers
│   ├── alembic/              # Database migrations
│   ├── scripts/              # One-shot tools (hash_password, arca_certificate, copy_data, vercel_build, seed_local, seed_monotributo_from_arca, e2e_prepare)
│   ├── tests/                # pytest suite (unit + integration on Postgres)
│   └── data/                 # Local storage root (gitignored)
└── docker-compose.yml
```

## Important Guidelines

### Security & Data Integrity
- Never commit files that likely contain secrets (.env, credentials.json, app.db)
- Validate input at system boundaries (user input, external APIs): Pydantic schemas with bounds, upload limits (4 MB, `%PDF-` magic bytes)
- Errors: generic messages to clients (unhandled errors return `{"detail": "Internal server error"}`); details go to logs, never stack traces or storage paths
- No command injection, XSS, or SQL injection vulnerabilities

### File Storage
- Invoice PDFs are stored through `get_storage()`, **not** in the database
- `stored_file.relative_path` is the storage key (`invoices/YYYY/MM/<uuid>.pdf`), identical for local and Blob
- `stored_file` tracks path, SHA-256, MIME type and size; reads are verified against the hash
- Blob objects are private and only served through `GET /api/invoices/{id}/pdf`

### Audit Trail
- `invoice_parse_attempt` table logs every parsing attempt
- Never overwrite parsing history
- Enables debugging and explains why invoices were flagged for review

### Simplicity Over Complexity
- Single-user application, one Postgres database, one storage bucket
- No microservices, no event-driven infrastructure
- No over-engineering: build only what's explicitly needed
- Manual correctness before automation

## Explicit Non-Goals

- Multi-user support
- Mobile-first UX (the UI is responsive down to phones, but not designed phone-first)
- Paid infrastructure (everything must fit free tiers)
- Fully automated/unattended invoice issuance (every invoice is confirmed by the user)

ARCA integration (Phases 7-8) is in progress; see `ROADMAP.md`.

## Working Agreement (applies to every task)

### Step 0 – Model & effort
Before any work, recommend the model and effort level that fit the task: the most capable model with high effort for architecture, migrations, ARCA/fiscal logic and security; a lighter setup for mechanical edits. Claude cannot switch its own model or effort, so state the recommendation and wait for the user to switch (`/model`, `/effort`) or confirm.

The recommendation is made twice: for planning (before plan mode) and for implementation (in the plan). **After the plan is approved, stop before writing any code**: restate the recommended model and effort for implementation and wait until the user has switched or confirmed. Plan approval alone is not permission to start implementing.

### Step 1 – Plan mode
Any non-trivial task (new feature, roadmap phase, schema change, refactor) starts in plan mode:
1. Read this file, `ROADMAP.md` and the docs relevant to the task.
2. Explore the affected code.
3. Present a plan covering approach, files touched, migrations, tests and UX, plus any open questions.
4. After approval, stop and ask the user to switch to the recommended model/effort (Step 0); implement only once they confirm.

### Engineering standards
- **Design:** clear layering (API → services → models); business logic lives in services, not routers or components. Use small, explicit abstractions (e.g. a storage interface with local and cloud implementations) only where a second implementation exists or is planned. Favor composition and dependency injection (FastAPI `Depends`) over globals.
- **Code quality:** type hints everywhere (Python and TypeScript `strict`), Pydantic/Zod validation at boundaries, no dead code, no magic numbers, meaningful names, small functions. Follow existing conventions before introducing new ones.
- **Errors:** fail loudly and explicitly; consistent API error shape; never leak stack traces or internal paths to clients.
- **Security:** secrets only via environment variables; never log credentials, tokens, certificates or private keys.
- **Audit-safety first:** respect the snapshot philosophy and migration rules above, which override convenience.

### Testing (test pyramid)
- **Unit (most):** pytest for services and pure logic (parsing, FX, Monotributo calculations, ARCA request building). External services are mocked at the boundary.
- **Integration (some):** API tests with FastAPI `TestClient` against a real Postgres (Docker), covering migrations, auth and storage.
- **End-to-end (few):** Playwright for critical user flows only (login, upload → lock, issue invoice).
- Every feature or bug fix ships with tests at the lowest level that can catch the bug. `make test` must pass before a task is considered done.

### UX & UI
- Before writing or modifying any frontend code, use the frontend-design skill.
- Use shadcn/ui components and Tailwind; keep a consistent, clean and calm visual language (spacing, typography, color for status only). Tokens live in `app/globals.css` (paper/ink/celeste, status colors only for the exclusion window); layout pieces in `components/page.tsx`.
- All UI text in Spanish (Argentine voseo), including user-facing API errors.
- Responsive down to 360 px: check phone and tablet widths (`e2e/responsive.spec.ts`).
- Every async action has loading, empty, success and error states, plus clear feedback (toasts or inline messages).
- Destructive or irreversible actions (delete, lock, issue invoice to ARCA) require explicit confirmation showing exactly what will happen.
- Forms: inline validation, sensible defaults, Argentine locale formatting (ARS, dates).
- Accessible by default: labels, keyboard navigation, sufficient contrast.

### Definition of done
- Roadmap checkboxes updated in `ROADMAP.md`.
- Docs updated when architecture, schema or commands change.
- Tests pass; app runs locally via `make up`.
- Summarize what changed, what was verified and what was not.

## Related Documentation

- `README.md` - Project goals and overview
- `ARCHITECTURE.md` - Design decisions and module structure
- `DATABASE.md` - Concrete schema specification
- `DATA_MODEL.md` - Database design rationale and SQLite tradeoffs
- `MIGRATIONS.md` - Migration strategy and Docker usage
- `DEPLOY.md` - Deployment runbook: Vercel/Neon/Blob setup, env vars, data copy, verification
- `ROADMAP.md` - Phase-by-phase implementation plan
