# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Tevildo** is a local-first personal application for tracking invoicing and income for Argentine *Monotributo* taxpayers. It helps prevent category overruns by maintaining an auditable record of invoices, exchange rates, and accumulated income.

**Critical Design Principle:** Auditability over automation. Every invoice preserves the exact exchange rate used, and historical data must remain immutable and explainable.

## Tech Stack

- **Backend:** FastAPI (Python) + SQLite + SQLAlchemy + Alembic
- **Frontend:** Next.js (App Router) + shadcn/ui
- **Deployment:** Docker (backend), local-first architecture
- **Processing:** pdfplumber, pypdf, Tesseract (OCR), openpyxl

## Development Commands

### Quick Start

**First time setup:**
```bash
make up          # Start services (builds Docker image)
make migrate     # Apply database migrations
```

**Verify it works:**
- http://localhost:8000 - API health check
- http://localhost:8000/docs - Interactive API docs

### Backend (via Docker)

The backend runs in Docker for environment consistency. Use the Makefile for convenience:

```bash
# Development workflow
make help        # Show all available commands
make up          # Start backend services (with build)
make down        # Stop services
make logs        # View logs (follow mode)
make shell       # Open bash shell in backend container

# Database migrations
make migration msg="describe change"  # Generate new migration
make migrate                          # Apply pending migrations
make db-reset                         # Reset database (destructive!)

# Testing (when implemented)
make test        # Run all tests
```

**Without Make (direct docker compose):**
```bash
docker compose up --build
docker compose exec backend alembic upgrade head
docker compose exec backend alembic revision --autogenerate -m "describe change"
docker compose exec backend pytest
```

### Data Directory

- Backend persistent data: `./backend/data:/app/data`
- Environment variable: `TEVILDO_DATA_DIR=/app/data`
- SQLite database: `backend/data/app.db`
- Invoice PDFs: `backend/data/invoices/`

## Architecture Essentials

### Invoice Lifecycle States

1. `UPLOADED` - PDF received, no parsing yet
2. `PARSED` - Successfully parsed by automated system
3. `NEEDS_REVIEW` - Parsing ambiguous or missing fields, requires manual review

### Data Model Critical Concepts

**Snapshot Philosophy (VERY IMPORTANT):**
- Once an invoice is locked (`locked_at` is set), financial fields are **immutable**
- Exchange rates (`fx_rate`, `fx_date`, `fx_source`) are stored per invoice, never recomputed
- Category versions are versioned by validity period; invoices reference the version active at issue time
- This ensures audit-safe historical reports that never change when regulations or FX rates change

**Database Design Conventions:**
- All IDs are UUID v4 stored as TEXT
- Dates stored as ISO-8601 TEXT: `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM:SSZ`
- Booleans stored as INTEGER (0/1) with CHECK constraints
- SQLite foreign keys must be enabled: `PRAGMA foreign_keys = ON`

### Key Services (when implemented)

- `pdf_parser.py` - Extracts structured data from invoice PDFs (best-effort, not authoritative)
- `fx_provider.py` - Resolves official exchange rates by date (deterministic, persisted per invoice)
- `reporting.py` - Generates Excel summaries and ZIP packages for accountants

### Monotributo Logic

- Category tables (`monotributo_category_version`) are **immutable once created**
- New regulatory changes create new versions, never modify existing ones
- Calculations always reference the invoice issue date and the category table valid at that time
- Split into two tables:
  - `monotributo_category_version` - version metadata (name, validity period)
  - `monotributo_category_limit` - actual limits per category within a version

## Database Migrations

**Non-Negotiable Rules:**
1. All schema changes go through Alembic migrations
2. Never edit a committed migration
3. No manual `ALTER TABLE` on user databases
4. Backward compatibility preferred over rewrites
5. Migrations must preserve audit-safety

**SQLite Limitations:**
- No `DROP COLUMN` support
- Limited `ALTER TABLE` capabilities
- When needed: create new table, copy data, drop old, rename new
- Alembic scripts must handle this explicitly

**Workflow:**
1. Modify SQLAlchemy models in `backend/app/models/`
2. Generate: `alembic revision --autogenerate -m "description"`
3. **Manually review** generated operations
4. Apply: `alembic upgrade head`
5. Commit migration file

## Code Structure (when implemented)

```
tevildo/
├── frontend/              # Next.js + shadcn/ui
├── backend/
│   ├── app/
│   │   ├── api/          # FastAPI endpoints
│   │   ├── models/       # SQLAlchemy ORM models
│   │   ├── services/     # Business logic (parsing, FX, reporting)
│   │   └── settings.py   # Configuration
│   ├── data/
│   │   ├── app.db       # SQLite database (gitignored)
│   │   └── invoices/    # Stored PDFs (gitignored)
│   └── main.py          # FastAPI entrypoint
└── alembic/             # Database migrations
```

## Important Guidelines

### Security & Data Integrity
- Never commit files that likely contain secrets (.env, credentials.json, app.db)
- Validate input at system boundaries (user input, external APIs)
- No command injection, XSS, or SQL injection vulnerabilities

### File Storage
- Invoice PDFs stored on filesystem, **not** in database
- `stored_file` table tracks metadata (path, SHA256, MIME type, size)
- Enables integrity checks and deduplication

### Audit Trail
- `invoice_parse_attempt` table logs every parsing attempt
- Never overwrite parsing history
- Enables debugging and explains why invoices were flagged for review

### Simplicity Over Complexity
- This is a local-first, single-user application
- No microservices, no event-driven infrastructure
- No over-engineering: build only what's explicitly needed
- Manual correctness before automation

## Explicit Non-Goals

- ARCA/AFIP integration
- Multi-user support
- Cloud hosting (initially)
- Mobile-first UX
- Automated invoice issuance

## Working Agreement (applies to every task)

### Step 0 – Model & effort
Before any work, recommend the model and effort level that fit the task: the most capable model with high effort for architecture, migrations, ARCA/fiscal logic and security; a lighter setup for mechanical edits. Claude cannot switch its own model, so state the recommendation and wait for the user to switch (`/model`) or confirm.

### Step 1 – Plan mode
Any non-trivial task (new feature, roadmap phase, schema change, refactor) starts in plan mode:
1. Read this file, `ROADMAP.md` and the docs relevant to the task.
2. Explore the affected code.
3. Present a plan covering approach, files touched, migrations, tests and UX, plus any open questions.
4. Implement only after the plan is approved.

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
- Use shadcn/ui components and Tailwind; keep a consistent, clean and calm visual language (spacing, typography, color for status only).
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
- `ROADMAP.md` - Phase-by-phase implementation plan
