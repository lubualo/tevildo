# 🗺️ Tevildo – Project Roadmap

This roadmap translates Tevildo’s **design and architecture** into an ordered, low-risk execution plan.

It is intentionally conservative, local-first, and optimized for correctness over speed — while still being **reproducible across machines** via Docker for the backend.

---

## Guiding Principles

- Build **vertically**, not horizontally
- Each phase must leave the app in a **usable, coherent state**
- Prefer **manual correctness** before automation
- Avoid speculative features
- Keep everything **audit-safe** and explainable

---

## Phase 0 – Foundations (Blocking) [COMPLETED] ✅

**Goal:** Make the project safe to evolve, and trivial to run on any machine.

### Backend
- [x] FastAPI project scaffold
- [x] Application settings & config loading
- [x] Local filesystem layout (`data/`, `invoices/`)
- [x] SQLite connection with foreign keys enabled

### Docker (Backend)
- [x] `backend/Dockerfile` for the FastAPI runtime
- [x] `docker-compose.yml` for local development
- [x] Bind-mount persistent app data (DB + PDFs):
  - `./backend/data:/app/data`
- [x] Env var convention:
  - `TEVILDO_DATA_DIR=/app/data`

### Database
- [x] SQLAlchemy models aligned with `DATABASE.md`
- [x] Alembic setup
- [x] Initial migration (baseline schema)

### Definition of done
- [x] App starts locally (via Docker)
- [x] Database can be created from scratch via migrations
- [x] Persistent data survives container restarts (volume/bind mount)
- [x] No business logic yet

**Completed:** 2025-12-21

---

## Phase 1 – Invoice Ingestion (MVP) [COMPLETED] ✅

**Goal:** Replace spreadsheets with a trusted source of truth.

### Backend
- [x] Upload invoice PDF endpoint
- [x] Persist `stored_file` with SHA256 hash
- [x] Create `invoice` in `UPLOADED` state
- [x] Pydantic schemas for type-safe API responses
- [x] Invoice list endpoint (GET /api/invoices) with pagination
- [x] Invoice delete endpoint (DELETE /api/invoices/{id})
- [x] Invoice detail endpoint (GET /api/invoices/{id})
- [x] Invoice PDF serving endpoint (GET /api/invoices/{id}/pdf)
- [x] Invoice update endpoint (PUT /api/invoices/{id})
- [x] Invoice lock endpoint (POST /api/invoices/{id}/lock)

### Frontend
- [x] Next.js 16 setup with App Router
- [x] shadcn/ui + Tailwind CSS v4
- [x] Upload page with file picker
- [x] Invoice list page with table
- [x] Status badges with color coding
- [x] Navigation between upload and list pages
- [x] Delete functionality with confirmation dialog
- [x] Invoice detail / edit screen with PDF viewer
- [x] React Hook Form + Zod validation
- [x] Auto-calculation for currency conversion (fx_rate × total_original = total_ars)
- [x] Locked status indicators in list and detail views

### Definition of done
- [x] User can upload PDFs via web UI
- [x] User can see list of uploaded invoices
- [x] User can manually input all invoice data
- [x] Totals and dates persist correctly
- [x] User can lock invoice snapshot

**Completed:** 2025-12-24

---

## Phase 2 – Parsing & Review Loop [COMPLETED] ✅

**Goal:** Assist the user, never override them.

### Backend
- [x] PDF parsing service with pdfplumber
- [x] Regex patterns for Type C and Type E invoices
- [x] Confidence scoring per field (0.0 to 1.0)
- [x] `invoice_parse_attempt` table persistence
- [x] Auto-parsing on upload
- [x] Status updates based on confidence (PARSED ≥0.7, NEEDS_REVIEW <0.7)
- [x] Performance benchmarking (~0.3s parse time)

### Frontend
- [x] Parse attempts API endpoint
- [x] Parsed data display in detail view
- [x] "Copy All to Form" button for bulk accept
- [x] Auto-calculation trigger after copying parsed data
- [x] Confidence badge display
- [x] Status badges hidden when invoice is locked

### Definition of done
- [x] Parsing never mutates locked data
- [x] All attempts are auditable
- [x] User has explicit control over accepting parsed data
- [x] Type-safe interfaces for parsed data

**Completed:** 2025-12-24

---

## Phase 3 – Monotributo Tracking [COMPLETED] ✅

**Goal:** Prevent category overruns.

### Slice 1: Category Management [COMPLETED] ✅

**Backend**
- [x] Monotributo category version and limit models
- [x] Database schema with versioning support (version_id, valid_from, valid_to)
- [x] ARCA web scraper (requests + BeautifulSoup)
- [x] Parse all category fields (income limits, physical limits, monthly payments)
- [x] GET endpoint for current categories
- [x] POST endpoint to update from ARCA with change detection
- [x] Version comparison logic (detects data changes)
- [x] Auto-increment version names (2025-v1 → 2025-v2)

**Frontend**
- [x] TypeScript schemas for Monotributo data
- [x] Categories page (`/monotributo`) with four sections:
  - Annual income limits (services/goods)
  - Physical/consumption limits (surface, electricity, rent)
  - Monthly payments - services
  - Monthly payments - goods
- [x] "Update from ARCA" button with status messages
- [x] Version badge and validity date display
- [x] Navigation links between pages
- [x] Argentine locale formatting (ARS currency, numbers)

**Completed:** 2025-12-24

### Slice 2: Usage Tracking Dashboard [COMPLETED] ✅

**Backend**
- [x] User settings table (company name, current category, income type)
- [x] GET/PUT /api/settings endpoints
- [x] GET /api/monotributo/usage endpoint with rolling 12-month calculations
- [x] Usage percentage and remaining margin per category
- [x] Traffic-light status logic (safe <70%, warning 70-90%, danger >90%)

**Frontend**
- [x] Dashboard home page (`/`) replacing upload page
- [x] Summary cards: rolling total, current category, invoice count
- [x] Category usage table with all A-K categories (sorted K→A)
- [x] Visual progress bars and traffic lights (🟢🟡🔴)
- [x] Click-to-select category functionality
- [x] Upload moved to `/upload` page
- [x] Navigation updates across all pages

**Completed:** 2025-12-25

### Definition of done
- [x] Correct calculations for past and current invoices
- [x] Only locked invoices counted in rolling totals
- [x] Visual warnings when approaching category limits

---

## Phase 4 – Reports & Exports [COMPLETED] ✅

**Goal:** Accountant-ready outputs.

### Backend
- [x] Excel report generator with 3 sheets (Summary, Invoices, Monthly Breakdown)
- [x] ZIP export with PDFs grouped by month + Excel report
- [x] Full backup export (all PDFs, JSON data, settings)
- [x] GET /api/reports/excel endpoint
- [x] GET /api/reports/zip endpoint
- [x] GET /api/reports/backup endpoint
- [x] Professional formatting (headers, borders, currency)
- [x] Meaningful filenames with company name and date

### Frontend
- [x] "Export Excel" button on dashboard
- [x] Export & Backup section in Settings page
- [x] Three export options with descriptions

### Definition of done
- [x] Accountant can work without re-processing data
- [x] Exports are reproducible
- [x] All invoice PDFs included in ZIP/backup

**Completed:** 2025-12-25

---

## Phase 5 – Cloud-Ready Backend (still runs locally) [COMPLETED] ✅

**Goal:** Make the app deployable to free cloud hosting without losing local development.

**Target stack (all free tier):** Vercel Hobby (Next.js + FastAPI as Python functions, region `gru1`, same domain), Neon Postgres (via Vercel Marketplace), Vercel Blob (PDFs, served only through the API).

### Backend
- [x] `DATABASE_URL` from env; SQLite `PRAGMA` listener only applies to SQLite engines
- [x] Verify the existing migration chain runs cleanly on Postgres (never edit committed migrations)
- [x] `docker-compose.yml` adds a `postgres` service (local mirrors prod)
- [x] Storage abstraction: `local` (filesystem, dev) and `blob` (Vercel Blob, prod); `relative_path` becomes the object key, SHA-256 kept
- [x] Remove boot-time work for serverless: migrations become an explicit step, category seeding becomes a one-shot script/admin endpoint
- [x] Drop unused Tesseract from the Docker image; remove `--reload` outside dev

### Auth (single user)
- [x] Credentials from env: `TEVILDO_USERNAME`, `TEVILDO_PASSWORD_HASH` (argon2), `SESSION_SECRET`
- [x] `POST /api/auth/login` / `logout`: signed `httpOnly`, `Secure`, `SameSite=Lax` session cookie
- [x] Every router protected except health + login

### Hardening (public internet)
- [x] Input validation at boundaries: upload size/MIME limits, field validation on all write endpoints
- [x] Consistent error responses; no stack traces or internal paths leaked
- [x] Frontend error states for failed requests

### Frontend
- [x] Replace hardcoded `http://localhost:8000` with relative `/api/...` (dev proxy via Next rewrites)
- [x] `/login` page + middleware redirect when unauthenticated

### Tests (added in this phase)
- [x] pytest suite (`make test`): unit + integration on a real Postgres (`tevildo_test`), transaction-per-test isolation, migration drift check; ad-hoc parser/ARCA scripts folded in
- [x] Playwright e2e (`make e2e`): login and upload → lock on an isolated stack (`tevildo_e2e`)
- [x] One-time SQLite → Postgres copy script with full verification (`make copy-sqlite`)

### Runtime upgrades
- [x] Python 3.14, Node 26, Postgres 18, Next.js 16.5, React 19.3 (newest versions Vercel/Neon support)

### Deferred
- Login rate limiting → Phase 9 (with TOTP)

### Docs
- [x] Update `CLAUDE.md`, `ARCHITECTURE.md`, `MIGRATIONS.md` (Postgres, cloud hosting, ARCA no longer non-goals)

### Definition of done
- [x] `make up` runs the full app locally on Postgres with login
- [x] No behavior change for existing features

---

## Phase 6 – Deploy & Data Migration

**Goal:** Tevildo online at `*.vercel.app`, with existing data moved verifiably.

**Status:** ✅ Complete (2026-12-13). Live at https://tevildo.vercel.app; runbook in `DEPLOY.md`.

- [x] Vercel project (frontend + Python functions, region `gru1`), Neon + Blob provisioned via Marketplace (Vercel Services; Neon `sa-east-1`; separate Neon branch and Blob store for Preview)
- [x] Secrets only in Vercel env vars
- [x] `alembic upgrade head` against Neon in the Vercel build (`scripts/vercel_build.py`, advisory lock; a failure deploys nothing), never at function startup
- [x] Strong Production password, separate from local/preview (`make auth-setup`, `TEVILDO_PASSWORD_HASH` for Production only)
- [x] Neon `neondb_owner` password rotated before the data copy (a connection string was exposed during setup on 2026-12-13; it was also redacted from local Claude transcripts)
- [x] One-time migration script (`scripts/copy_data.py`): local Postgres rows → Neon, local PDFs → Blob, **re-verify every SHA-256** after upload; pre-flight requires every invoice to be complete
- [x] Data copied into production (`make copy-data`, 2026-12-13): 10 invoices, 10 PDFs, ARS 41,147,180.87
- [x] Copy rehearsed on Preview (2026-12-13): 10 invoices, 10 PDFs, ARS 41,147,180.87 all-time and rolling; dashboard, PDFs and exports checked in the browser
- [x] Row counts and rolling totals match before/after (checked by the copy itself, and over HTTPS by `scripts/verify_deployment.py` / `make verify-prod`)
- [x] `make verify-prod` passes against production (16/16 checks)
- [x] Excel / ZIP / backup exports work against Postgres + Blob (edge cases: no invoices, unlocked invoices, missing PDFs listed in README.txt)

### Definition of done
- [x] Production app shows the same invoices, totals and PDFs as local
- [x] Unauthenticated requests get 401 / redirect to login

---

## Phase 6.5 – Monotributo Windows as ARCA Computes Them

**Goal:** The totals Tevildo shows match the two windows ARCA actually uses, so the category and exclusion figures can be trusted before issuance (Phase 8) relies on them.

**Status:** ✅ Complete (2026-12-14). Deployed with #5; `make verify-prod` passes against production (16/16 checks, same windows and totals as the local data).

**Context:** The Monotributo law (Annex to Ley 24.977) uses two different windows, and one rolling total (`services/usage.py`, 366 days in floats) used to stand in for both:
- **Recategorización** (art. 9): every semester, gross income of the 12 closed calendar months ending June 30 (due by August 5) or December 31 (due by February 5) sets the category.
- **Exclusión** (art. 20 a): rolling; at each new income, the last 12 months including that income must stay under the category K limit.

Rules, sources and the open questions are in `DATA_MODEL.md` §7. Decided 2026-12-14: the rolling window takes the most pessimistic reading, the recategorization uses the table in force on its date, and annualization counts the start month whole (ARCA's example). Still open: issue date vs devengado, and which K applies when the exclusion window spans two tables.

### Backend
- [x] One window module (`services/windows.py`) used by the dashboard, Excel, accountant ZIP, `copy_data` and `verify_deployment`; `services/usage.py` removed
- [x] Rolling window in months, not days (the 12 full months before the income's month plus that month: the most pessimistic reading), on Argentina's date instead of the server's UTC date
- [x] Recategorization windows: the semester in progress and the last closed one, with total, projected category, headroom, and annualization under 12 months of activity (`user_settings.activity_start_date`, additive migration)
- [x] Exclusion check against category K (today's table), plus every locked invoice judged against K of the table in force at its issue date
- [x] Unlocked invoices inside each window reported as "pending" (not added to the audited total)
- [x] `Decimal` end to end; the usage API sends money as exact decimal strings
- [x] ARCA table dates parsed ("Valores de aplicación desde"); a new version only when the limits change, closing the previous one where it starts
- [x] Credit notes subtract from the windows (done in step 8.5: an invoice doesn't count in a window that also holds its locked credit note; `DATA_MODEL.md` §7, decision 5)

### Frontend
- [x] Dashboard shows the three windows with their date ranges ("Exclusión: últimos 12 meses", "Recategorización en curso (ene–dic 2026)", "Última recategorización (jul 2025–jun 2026)"), plus pending invoices
- [x] Alerts match the rules: only the rolling total against category K is warning/danger; going over your own category is information (projected category and headroom)
- [x] Settings: activity start date (inicio de actividad)

### Tests
- [x] Unit tests for window edges: boundary days, semester rollovers (Dec 31 → Jan 1, Jun 30 → Jul 1), leap years, Argentina's date (`tests/test_windows.py`)
- [x] Unit tests for the rules: table by date, annualization, K vs own category, pending, history (`tests/test_monotributo_status.py`)
- [x] Usage, exports, `copy_data`, `verify_deployment`, scraper versioning and settings tests updated; e2e checks the dashboard windows

### Definition of done
- [x] For the local data, the recategorization total for Jan–Dec 2026 and the rolling total match a hand calculation (ARS 41,147,180.87 both on 2026-12-13; annualized Jan–Dec 44,887,833.68 → projected F)
- [x] Exports (Excel, ZIP, `verify-prod`) use the same windows as the dashboard
- [x] After the merge deploys: set "Inicio de actividad" in production Settings (the column only exists once the deploy migrates), then `make verify-prod` passes (2026-12-14)
- [x] Window rules decided (`DATA_MODEL.md` §7, 2026-12-14); issue date vs devengado still open

---

## Phase 6.6 – UI Refresh and USD Reference [COMPLETED] ✅

**Goal:** Usable on phone, tablet and desktop, in one calm visual language, and readable in dollars.

**Status:** ✅ Complete (2026-12-14). Deployed with #7; the MEP quote loads in production and `make verify-prod` passes (16/16).

Decided 2026-12-14: US$ uses the **dólar MEP**; quotes are fetched and stored append-only; one ARS/US$ switch (remembered per device) on Resumen and Categorías; the whole UI in Spanish.

### Backend
- [x] `fx_reference_rate` table (additive migration, append-only) and `services/fx_reference.py`: dolarapi.com first, ArgentinaDatos as fallback, at most hourly, last stored quote served as stale when both fail
- [x] `GET /api/fx/usd` (session required), money as a decimal string, 503 when no quote exists
- [x] `FX_FETCH_ENABLED` (tests and e2e off; e2e seeds a quote)
- [x] User-facing API errors in Spanish

### Frontend
- [x] Visual system: paper/ink palette, one celeste accent, status colors only for exclusion, IBM Plex Sans, no emojis, toasts instead of `alert()`
- [x] Responsive shell: top bar from `md` up, bottom tab bar on phones
- [x] Upload moved into Facturas: dialog on desktop, bottom drawer on phones; `/upload` redirects
- [x] Resumen: exclusion runway, recategorization panels, and a category ladder (scale to K plus the three nearest categories) instead of the 11-row table
- [x] Categorías: one table with Ingresos / Cuota mensual / Límites físicos views, services/goods switch, your and the projected category highlighted
- [x] ARS/US$ switch with the quote and its date always shown; approximate monthly equivalent (annual ÷ 12) of every annual limit
- [x] Facturas: cards on phones, table from `md` up; delete moved to the invoice page
- [x] Factura: stacked layout, PDF opens in a new tab below `lg`, sticky Guardar/Bloquear on phones
- [x] Ajustes: current category select (no more clickable table rows), sign out on phones

### Tests
- [x] Unit/integration: provider parsing and validation, freshness, fallback, stale, append-only, API (`tests/test_fx_reference.py`)
- [x] E2E: flows updated to the dialog upload and Spanish UI; `responsive.spec.ts` (phone and tablet: no sideways scroll, drawer vs dialog, ARS/US$ switch, monthly equivalents)

### Definition of done
- [x] After the merge deploys: the MEP quote loads in production from `gru1` (first `/api/fx/usd` after the deploy returned 200 with an empty table, no provider warnings), and `make verify-prod` still passes (16/16, 2026-12-14)

---

## Phase 7 – ARCA Connectivity (homologación)

**Goal:** Prove ARCA web services work from the production host before building features on top.

Decided 2026-12-18: two steps. Step 1 checks that the server can reach ARCA (no certificate); step 2 logs in and reads the last numbers. Homologación credentials live only in local and Preview (a separate certificate each), none in Production until Phase 9. The access ticket is stored unencrypted for now; revisit in Phase 9, when a ticket could issue real invoices.

### Step 1: reach ARCA
- [x] ARCA-only TLS context (`services/arca/transport.py`): only the production invoice host fails with "dh key too small", and leaving out DHE ciphers fixes it without lowering the security level
- [x] `arca_request_log` table (additive migration): every request/response persisted, failures included, secrets redacted, never overwritten
- [x] Health checks of WSAA, WSFEv1 and WSFEXv1 in both environments: `POST /api/arca/check` and "Conexión con ARCA" in Ajustes
- [x] All six answer from local (2026-12-18)
- [x] **Run it from the deployed Vercel function**: all six answer from the preview and from production (2026-12-18), so ARCA doesn't block Vercel and no relay is needed

### Step 2: log in and read the last numbers
- [x] Tool to create the key and request, and to check the certificate (`make arca-cert`, `make arca-cert-finish`); `ARCA_CUIT`, `ARCA_CERT_B64`, `ARCA_KEY_B64` as env secrets (never in repo, DB or Blob)
- [x] Homologación certificates created in WSASS (`tevildolocal`, `tevildopreview`), each authorized for `wsfe` and `wsfex` (2026-12-20; WSASS names allow only letters and digits)
- [x] WSAA client (TRA signed with `cryptography`, SOAP via `zeep`); access ticket (12h) kept in `arca_access_ticket`, requested by one function at a time
- [x] Last-authorized-number calls for WSFEXv1 (E) and WSFEv1 (C), shown in Ajustes

### Definition of done
- [x] WSAA login + last-number queries succeed from local and from Vercel (2026-12-20: punto de venta 1, E and C both 0 in homologación, from local and from the PR preview)

---

## Phase 8 – Invoice Issuance (homologación)

**Goal:** Issue recurring invoices from templates instead of using the ARCA website.

Decided 2026-12-20: homologación only, in three steps (PRs). Puntos de venta in homologación: **C = 3, E = 4** (unused, and not to be confused with the real E invoices at punto de venta 2). Templates hold everything but the exchange rate (it changes daily, so it is chosen when issuing). The Monotributo check always warns, and confirming an invoice that would take the rolling total past K needs an explicit acknowledgement. Test invoices are saved as normal locked invoices marked with their ARCA environment, not filtered out of the totals (real data lives in production), so `make verify-prod` against local data will differ once test invoices exist. Credit notes are step 8.5.

### Step 1: templates
- [x] `invoice_template` table (additive migration): name, invoice type, punto de venta, client (E: country, tax ID abroad, address, language; C: document, IVA condition), description, optional amount, payment days, service period; archived instead of deleted
- [x] ARCA's code lists (countries, languages, document types, IVA conditions for C) read from homologación and kept in `services/arca/codes.json`
- [x] Issuer data for the PDF in Ajustes: domicilio comercial and ingresos brutos (`user_settings`)
- [x] Templates CRUD (`/invoices/templates`), in the backup and in `copy_data`
- [x] Duplicate a template for another client (same invoice; client name, address and document start empty)

### Step 2: issuance (backend)
Decided 2026-12-20, after checking the manuals (WSFEXv1 3.1.1, WSFEv1 4.8, QR spec 2025-02) and read-only calls to homologación: Factura E is always sent with `CanMisMonExt = S` (paid in USD into a USD account), and with ARCA's own rate for the business day before the invoice date (`FEXGetPARAM_Ctz`, rule 2053): shown, not editable. The invoice date is today or earlier, inside ARCA's window (E: 5 days back; C: 10 days back and not before the last C). `invoice.fx_rate` widened to `NUMERIC(12,6)` so the stored rate is exactly the declared one. A result that isn't known is settled by the invoice number, never by retrying.
- [x] Factura E via WSFEXv1 (`FEXAuthorize`, export type = services, USD + ARCA's cotización, `Fecha_pago`)
- [x] Factura C via WSFEv1 (`FECAESolicitar`, concepto = servicios, service period + due date, receiver's IVA condition)
- [x] Pre-issue Monotributo check (`services/issue_check.py`): rolling total against K at the invoice date and today, pending invoices counted (pessimistic), projected category; confirming past K needs `acknowledge_k`
- [x] Before sending, record "about to issue number N" (`arca_issuance`, committed first); only the request that sets `sent_at` sends; once, with a 60 s read timeout, never retried
- [x] One unresolved issuance (`pending`, `unknown`, `conflict`) blocks its sequence (environment + type + punto de venta): a partial unique index
- [x] Unknown result: "Consultar a ARCA" (`/resolve`, after 2 minutes) asks for that number (`FECompConsultar` / `FEXGetCMP`) and the last number; same invoice → authorized; not there and the number unused → not issued; anything else → conflict, left only by re-checking or by dismissing it with a note. `FEXGetLast_ID` is recorded; a WSFEX request Id is never reused (next = max(ARCA, local) + 1, unique index)
- [x] PDF generation (reportlab, deterministic) with the ARCA QR code (`https://www.arca.gob.ar/fe/qr/`), "COMPROBANTE DE PRUEBA – SIN VALIDEZ FISCAL" in homologación, English for E in English
- [x] Issued invoice created already locked (`status = ISSUED`, `arca_environment`); FX snapshot = rate declared to ARCA (`fx_source = "ARCA"`); a failed PDF keeps the CAE and `/complete` finishes it
- [x] The code refuses PRODUCCION (`services/arca/environment.py`, tested on issue, preview, resolve and both senders); issuances and the invoice's environment in the backup and `copy_data`
- [x] Verify in PR 3's live run: `Cuit_pais_cliente = 0` accepted for a client abroad with only a tax ID; homologación lists no puntos de venta for web services (verified from local, 2026-12-31: E 00004-00000001 and C 00003-00000001 authorized. The first E was rejected with 1550: `Permiso_existente` must be sent, empty, for services; fixed in `wsfex.py`)

### Step 3: issue flow
- [x] Issue flow: pick template → prefilled form → preview → confirm → CAE + PDF; unknown-result screen with "Consultar a ARCA"
- [x] The preview says what is left: pesos before K and before the projected category moves up (`left_to_k`, `category_left`)
- [x] The confirmation says when the invoice moves the projected category (information only, no acknowledgement)
- [x] The preview draws the category ladder: the recategorization total on the table from A to K, without and with the invoice (`check.ladder`)
- [x] Fields and outline buttons no longer turn grey on a computer in dark mode (the app has one light theme; `dark:` styles need a `.dark` class)
- [x] Emisiones (every issuance, unresolved first), conflict screen (sent vs found, dismiss with a note), "Completar" for a missing PDF, banner in Facturas while one is unresolved
- [x] Issued invoices: "Emitida" + "Prueba" badges, CAE, due date, punto de venta and a link to the issuance (`point_of_sale`, `arca_environment`, `issuance` in the invoice API)
- [x] PDF redesigned (same fields and legends, IBM Plex Sans embedded, still deterministic)
- [x] Issue one E (punto de venta 4) and one C (punto de venta 3) from local and from a preview (2026-12-31, all in homologación: local E 00004-00000001 and C 00003-00000001, preview E 00004-00000002 and C 00003-00000002; the four read back from ARCA equal to what was sent)
- [x] Production refuses to issue: `POST /api/issuance/preview` and `POST /api/issuance` answer 503 "Falta un certificado de ARCA válido en este servidor." (checked 2026-12-31; Production has no ARCA variables until Phase 9)

### Step 8.5: credit notes (after Phase 8, before Phase 9)
Decided 2026-12-31: full cancellations only (a wrong invoice is cancelled whole and issued again); Tevildo issues credit notes only for invoices it issued, and credit notes made on ARCA's website are uploaded as PDFs; a cancelled invoice stays locked and visible. Two PRs: the first records and counts credit notes and sends nothing new to ARCA, the second issues them in homologación.

**PR 1: credit notes recorded and counted**
- [x] Decide `DATA_MODEL.md` §7 question 5 (how a cancelled sale counts): the pessimistic reading, not confirmed by the accountant
- [x] `invoice.document_kind` and `invoice.cancels_invoice_id` (additive migration; one credit note per invoice, enforced by the database)
- [x] One counting rule in `services/windows.py`, used by the status, the pre-issue check, the Excel, both ZIPs, `copy_data` and `verify_deployment`
- [x] The parser recognizes a nota de crédito (codes 3, 8, 13, 21) and the invoice it names
- [x] Review page: document kind and "Factura que anula" (prefilled from the PDF); a credit note locks only against a locked invoice of the same type, currency and amount
- [x] "Anulada" on the invoice, links both ways, cancelled count on Resumen
- [x] Read-back: an authorized invoice is read from ARCA once and compared with what was sent ("Verificada en ARCA" / "No se pudo verificar" / "No coincide con ARCA"); "Verificar en ARCA" repeats it
- [x] `fx_date` of an issued invoice is the day ARCA's rate is from (new invoices only)
- [x] Wording: the "Prueba" badge of an issuance that made no invoice; "ID impositivo del cliente" for a Factura E
- [x] `make seed`: Ajustes, the category table and the two test templates for an empty local database (own values from the untracked `backend/data/seed.local.json`)
- [ ] Upload invoice `00002-00000003` and its credit note `00002-00000001` in production (the user, after the deploy)

**PR 2: issue credit notes through ARCA (homologación)**
Checked against the manuals (WSFEXv1 3.1.0, WSFEv1 4.8) on 2026-12-31. The credit note copies what was sent for the invoice, so only its date is chosen. E carries the invoice's own rate (2053) and names it in `Cmps_asoc` with the issuer's CUIT (2031); no `CanMisMonExt` (1605), `Fecha_pago` (1673) or `Forma_pago` (decided: left out; 1620 makes it mandatory only for type 19). C names it in `CbtesAsoc` (10197, 10040) and its `FchVtoPago` is its own date (10049, 10036). An invoice whose read-back differs from ARCA can still be cancelled, with a warning (decided).
- [x] Nota de crédito E (type 21) and C (type 13) from an invoice Tevildo issued (`services/arca/credit_note.py`): `arca_issuance.document_kind` and `cancels_issuance_id` (additive migration), its own number sequence (the uniqueness indexes include the kind), one live credit note per invoice (partial unique index); same protocol as an invoice (`record_and_send`), PRODUCCION refused at every step
- [x] "Anular con nota de crédito" from the invoice or its issuance (`/invoices/issuances/[id]/cancel`): preview (the credit note as a comprobante, the Monotributo totals without the invoice), confirmation, result; PDF with the cancelled invoice's number and ARCA's QR; the credit note is saved as a locked `invoice` row, so "Anulada", totals and exports need no new rule
- [x] Tests: requests against the manuals, the protocol with ARCA faked, refusals, sequences, the PDF (`tests/test_credit_note_issuance.py`); e2e for the flow at 360 px (`e2e/credit-note-issuance.spec.ts`)
- [ ] Test run: cancel the four test invoices of 2026-12-31, one at a time. Done from local (2026-12-31, homologación): Nota de crédito E 00004-00000001 (request Id 4) and C 00003-00000001, both authorized without observations and read back equal to what was sent; the local rolling total went to 0 with two invoices "Anulada". Left: the two invoices of the preview database (E 00004-00000002, C 00003-00000002), from the preview deployment once this is pushed

### Definition of done
- [x] E and C invoices issued in homologación, with PDF, QR and full request log (Token and Sign redacted in every local log row; the preview database was not inspected)

---

## Phase 9 – Go Live

- [ ] TOTP second factor (`pyotp`) required before production issuance
- [ ] Login rate limiting / lockout (needs shared state on serverless, e.g. a Postgres table)
- [ ] Production certificate (Administrador de Certificados Digitales) linked to `wsfex` and `wsfe`
- [ ] Web-services puntos de venta created (likely one per service), and the templates switched to them
- [ ] First low-value real invoice issued and verified in ARCA

---

---

## Ongoing – Polish Backlog

**Goal:** Make it pleasant to use long-term. No phase gate: pick items up when they become annoying.

- UI refinements
- Performance cleanup (only if needed)

---

## Known Issues & Technical Debt

### Critical (Audit-Safety)
- ~~**FX Rate Date Bug**: Currently `fx_date` defaults to current date instead of invoice issue date. This breaks the snapshot philosophy - exchange rates must reflect the rate **at the time the invoice was issued**, not when it was uploaded. Fix: Auto-set `fx_date` to `issue_date` when user doesn't provide it.~~ **FIXED 2025-12-25**: `fx_date` now automatically matches `issue_date` whenever an `fx_rate` is present. Field removed from UI (read-only display only).

- ~~**Locked invoices can be deleted**: `DELETE /api/invoices/{id}` had no lock check, so a locked (audited) invoice and its PDF could be removed.~~ **FIXED 2026-12-13**: deleting a locked invoice returns 400 and the list shows no Delete for locked rows. Decision: lock is final (no void, no unlock); mistakes are prevented by the lock confirmation instead.
- ~~**Lock accepts incomplete invoices**: locking did not require `issue_date` / `total_ars`, so a locked invoice could be missing from usage totals.~~ **FIXED 2026-12-13**: `services/invoice_rules.py` requires issue date, type, number, currency and ARS total (plus original total and FX rate for foreign currency); lock returns 422 otherwise. The UI only offers Lock when the saved invoice is complete and the form has no unsaved changes, and the confirmation dialog shows the exact values being locked. The one affected legacy invoice (`00002-00000010`, locked without ever being saved) was deleted and re-uploaded from its verified PDF.

### Deployment limits (accepted, revisit when they bite)
- **4.5 MB response cap on Vercel Functions**: the accountant ZIP and the full backup are built in memory and returned in one response (today ~0.8 MB for 10 PDFs, so roughly 50 invoices of headroom). Fix when needed: stream them, or write the archive to Blob and hand out a short-lived download.
- **Sync Blob calls block the event loop**: `BlobStorage` uses the SDK's sync API inside `async def` routes. Harmless for one user; move to the async API or a threadpool if requests ever overlap.
- **Backup JSON stores money as floats** (`data/invoices.json`): fine at these magnitudes, but a lossless backup should write amounts as strings.
- ~~**Credit notes are not tracked**: an authorized invoice that is later cancelled needs a nota de crédito in ARCA; Tevildo has no record type for it, so the user leaves such invoices out (e.g. `00002-00000003`).~~ **FIXED in step 8.5**: a credit note is uploaded, linked to its invoice and locked; the pair shows as cancelled. Still open: the accountant has not confirmed in which period a cancelled sale stops counting (`DATA_MODEL.md` §7, decision 5), and partial credit notes are refused.

### External dependencies (accepted)
- **The dollar quote comes from community APIs** (dolarapi.com, ArgentinaDatos): BCRA's own API reset connections when this was built. Acceptable because US$ is display only (never fiscal), every quote used is stored, and the last one keeps working when both are down. Revisit if BCRA's API becomes reachable from Vercel.

### Nice-to-Have
- ~~ARCA version date parsing (currently uses fetch date as fallback)~~ **FIXED 2026-12-13** (Phase 6.5): parses "Valores de aplicación desde"; versions saved earlier keep their fetch dates (immutable, see `DATA_MODEL.md` §5)

---

## Explicitly Deferred (Non-Goals)

- Multi-user support
- Mobile-first UX (the UI is responsive down to phones since Phase 6.6, but not designed phone-first)
- Paid infrastructure (everything must fit free tiers)
- Fully automated/unattended invoice issuance (every invoice is confirmed by the user)

---

## Roadmap Philosophy

If a feature:
- risks auditability
- adds operational complexity
- or reduces clarity

…it does **not** belong in Tevildo.
