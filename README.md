# 🐱 Tevildo

**Tevildo** is a local-first personal application designed to track invoicing and income for Argentine *Monotributo* taxpayers.

It helps prevent category overruns by keeping a precise, auditable record of invoices, exchange rates, and accumulated income, while generating clean reports for accountants.

> Tevildo is **not** integrated with ARCA/AFIP.  
> It is intended for **single-user, personal use**, running locally.

---

## 🎯 Goals

- Store issued invoices (PDFs)
- Automatically parse key data from invoices
- Track income in the windows ARCA uses (recategorización and exclusión)
- Monitor Monotributo category limits
- Persist exchange rate **per invoice**
- Generate Excel + ZIP reports for accountants
- Reduce manual errors and spreadsheet maintenance

---

## 🧱 Tech Stack

### Frontend
- **Next.js** (App Router)
- **shadcn/ui**
- Desktop-first UI, responsive by default

### Backend
- **FastAPI (Python 3.14)**
- REST API under `/api`, single-user login (argon2 + signed session cookie)

### Persistence
- **PostgreSQL 18** (Docker locally, Neon in production)
- Invoice PDFs behind a storage interface: local filesystem (dev) or private Vercel Blob (production)

### Processing
- PDF parsing: `pdfplumber`
- Excel generation: `openpyxl`
- ZIP exports: standard Python libs

---

## 🏗️ Architecture Overview

- **Monolithic but modular**: one Next.js app, one FastAPI app, one database
- Runs fully locally with Docker; deploys to free cloud hosting (Vercel + Neon + Vercel Blob) with the same code
- The browser only talks to one origin: `/api/*` reaches FastAPI through Next.js (dev) or on the same domain (production)
- No microservices
- Parsing is synchronous

See [ARCHITECTURE.md](ARCHITECTURE.md) for details.

Invoice lifecycle states:
- `UPLOADED`
- `PARSED`
- `NEEDS_REVIEW`

---

## 🧾 Core Concepts

### Invoice
Each invoice persists:
- Issue date
- Invoice type, point of sale, number
- Client data (if available)
- Currency (ARS / USD)
- Total amount (original currency)
- **Exchange rate used**
  - `fx_rate`
  - `fx_date`
  - `fx_source`
- Calculated total in ARS
- Tags / notes
- Original PDF file

**Key rule:**  
> Exchange rates are always stored per invoice to ensure long-term auditability.

---

## 📈 Monotributo Tracking

- Category tables are **versioned by validity period**
- Each version includes:
  - Category name
  - Annual ARS limit
  - Validity dates
- Each invoice is judged against the category table in force at its issue date

Computed metrics:
- Exclusión: rolling 12-month total against the category K limit (the only traffic-light alert)
- Recategorización: the semester window in progress and the last closed one, with projected category, annualization under 12 months of activity, and headroom
- Pending (unlocked) invoices shown apart from the audited totals

---

## 📊 Reports & Exports

- Excel summary report
  - Totals
  - Invoice detail
  - Monthly pivots
- Accountant package
  - Excel + ZIP with PDFs grouped by month
- Full backup export
  - All invoice PDFs + invoice and settings data as JSON

---

## 🚫 Explicit Non-Goals

- No multi-user support
- No mobile-first UX
- No paid infrastructure (everything must fit free tiers)
- No unattended invoice issuance (every invoice is confirmed by the user)

Cloud hosting and ARCA integration are planned; see [ROADMAP.md](ROADMAP.md).

---

## 🚀 Getting Started

### Prerequisites

- **Docker** and **Docker Compose** installed
- **Make** (optional, but recommended for easier commands)

### Quick Start

1. **Clone the repository**
   ```bash
   git clone <repository-url>
   cd tevildo
   ```

2. **Create your login**
   ```bash
   make auth-setup
   ```
   It asks for a password (12+ characters) and prints `TEVILDO_USERNAME`, `TEVILDO_PASSWORD_HASH` and `SESSION_SECRET`. Paste those lines into `backend/.env` (start from `backend/.env.example`). The backend refuses to start without them.

3. **Start everything**
   ```bash
   make up
   ```
   This starts Postgres, applies migrations, then starts the backend and the frontend.

4. **Open the app**
   - http://localhost:3000 – sign in with the username and password from step 2
   - On a fresh database, open **Monotributo** and click **Load categories from ARCA** once, or run `make seed`: it loads the category table and fills Ajustes and two test templates with made-up data (your own, if `backend/data/seed.local.json` has them; see `backend/scripts/seed_local.py`)

   Coming from the SQLite version? Run `make copy-sqlite` once to move `backend/data/app.db` into Postgres (it verifies every row and PDF hash).

### Common Commands

See all available commands:
```bash
make help
```

Key commands:
- `make up` / `make down` - Start / stop all services
- `make logs` - View logs
- `make shell` - Open shell in backend container
- `make migration msg="description"` - Create new migration
- `make migrate` - Apply pending migrations
- `make seed` - Fill an empty local database (Ajustes, categories, two test templates)
- `make test` - Backend test suite (pytest on Postgres)
- `make e2e` - End-to-end tests (Playwright, isolated database)

### Project Status

Phases 0–6 are complete: invoice ingestion, parsing and review, Monotributo tracking, reports, a cloud-ready backend, and the deployment: Tevildo runs at https://tevildo.vercel.app on free tiers (Vercel with Next.js and FastAPI on one domain in region `gru1`, Neon Postgres, private Vercel Blob), with migrations in the deploy build and the data moved by a verified one-time copy. See [DEPLOY.md](DEPLOY.md). Phase 6.5 is complete too: the Monotributo windows as ARCA computes them (recategorización and exclusión), taking the reading that counts the most income where the rules are ambiguous (`DATA_MODEL.md` §7). Next up: ARCA connectivity (Phase 7).

See [ROADMAP.md](ROADMAP.md) for detailed progress.

---

## 🗂️ Repository Structure

```yaml
tevildo/
├── frontend/ # Next.js + shadcn (e2e/ holds Playwright tests)
├── backend/
│ ├── app/
│ │ ├── api/ # FastAPI endpoints
│ │ ├── models/ # ORM models
│ │ ├── services/ # parsing, storage, ARCA, exports
│ │ ├── auth.py # Session handling
│ │ ├── settings.py
│ │ └── main.py # FastAPI entrypoint
│ ├── alembic/ # Database migrations
│ ├── scripts/ # One-shot tools (auth setup, SQLite copy, seeding)
│ ├── tests/ # pytest suite
│ └── data/ # Local PDF storage (gitignored)
├── docker-compose.yml
└── README.md
```
