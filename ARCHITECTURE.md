# 🏗️ Tevildo – Architecture & Design Decisions

This document explains the architectural decisions behind **Tevildo** and serves as a reference for contributors or AI agents working on the codebase.

---

## 🧠 Design Principles

1. **Auditability over automation**
   - Every invoice preserves the exact exchange rate used
   - Historical data must remain immutable and explainable

2. **Same code locally and in the cloud**
   - Runs fully locally with Docker Compose
   - Deploys to free cloud hosting without code changes; only environment variables differ
   - Local mirrors production: same database engine (Postgres), same storage interface

3. **Low operational complexity**
   - Managed free tiers, no servers to maintain
   - Minimal dependencies
   - Easy backups (one-click export)

4. **UI-driven workflow**
   - All corrections and validations happen in the custom UI
   - No reliance on framework admin panels

---

## 🧱 Architectural Style

- Modular monolith: one Next.js app, one FastAPI app, one database
- Clear layering: API (routers) → services (business logic) → models (ORM)
- Stateless backend: no boot-time work, no local disk dependency in production, so it can run as serverless functions

---

## 🌐 Deployment Topology

| | Local (`make up`) | Production / Preview (Vercel Hobby) |
|---|---|---|
| Frontend | Next.js dev server in Docker (`127.0.0.1:3000`) | Vercel Service `frontend` (Next.js) |
| Backend | FastAPI + uvicorn in Docker (`127.0.0.1:8000`) | Vercel Service `backend` (FastAPI as a Python function), region `gru1` |
| Database | Postgres 18 in Docker | Neon Postgres 18, `aws-sa-east-1`: branch `main` (production) and `preview` |
| PDF storage | Local filesystem (`backend/data`) | Private Vercel Blob stores `tevildo-pdfs` / `tevildo-pdfs-preview` |
| Migrations | One-shot `migrate` service | The backend's Vercel build (`scripts/vercel_build.py`) |

**One origin.** The browser only talks to one origin. In dev, Next rewrites `/api/*` to `BACKEND_URL`; on Vercel, root `vercel.json` declares both services and routes `/api/*` to the FastAPI service and everything else to Next.js, on the same domain. There is no CORS, and the session cookie is first-party.

**Neon connections.** The app uses the pooled URL (`DATABASE_URL`, PgBouncer in transaction mode): no server-side prepared statements, and the session timezone is pinned with `SET TIME ZONE 'UTC'` on connect (a startup `options` parameter would be rejected by the pooler). Migrations and the data copy use the direct URL (`DATABASE_URL_UNPOOLED`), which session-level features such as advisory locks need.

**Migrations on deploy.** The backend service's build hook (`[tool.vercel.scripts] build` in `backend/pyproject.toml`) runs `alembic upgrade head` against that environment's direct URL under a Postgres advisory lock, after dependencies are installed and before anything goes live. Any failure fails the build, so a deployment never runs against a schema it doesn't expect. Functions never migrate at startup.

**Environments stay apart.** Preview deployments get their own Neon branch, Blob store and session secret; no preview can read or write production data. `DEPLOY.md` is the runbook (provisioning, env vars, data copy, verification).

---

## 🔐 Authentication (single user)

- Credentials come from environment variables: `TEVILDO_USERNAME`, `TEVILDO_PASSWORD_HASH` (argon2id), `SESSION_SECRET`
- `POST /api/auth/login` checks them (constant-time username compare, argon2 verify, one generic error for any failure) and sets a signed session cookie: `tevildo_session`, httpOnly, Secure, SameSite=Lax, 12 h by default
- The cookie payload carries a fingerprint of the current credentials: changing the password or secret invalidates every session
- All data routes depend on `require_session`; a test walks the OpenAPI route list so a new unprotected route fails the suite
- The frontend's `proxy.ts` only redirects when the cookie is absent; verification always happens in the backend
- Prepared for TOTP (Phase 9): the payload records authentication methods (`amr: ["pwd"]`), so a second factor can be required without changing the cookie format
- Not yet built: login rate limiting (needs shared state on serverless; planned with TOTP)

---

## 🧩 Key Modules

### API Layer (`app/api/`)
- `auth` – login, logout, current session
- `invoices` – upload, list, detail, update, lock, delete, PDF download
- `monotributo` – category versions, ARCA update, Monotributo status (`/usage`: the windows against the limits)
- `reports` – Excel summary, accountant ZIP, full backup
- `settings` – user settings (company name, current category, income type, activity start date, issuer address and ingresos brutos)
- `templates` – invoice templates (list, create, edit, archive) and ARCA's code lists the form offers (`/codes`)
- `fx` – the dólar MEP reference quote for the ARS/US$ switch (`/usd`)
- `arca` – whether this server can reach ARCA's web services (`/check`), whether it has a certificate (`/credentials`), and the last authorized invoice numbers (`/last-numbers`)
- `issuance` – issuing an invoice from a template: preview (number, ARCA's rate, Monotributo check), issue, list, resolve an unknown result, dismiss a conflict, complete a PDF that failed

### Services (`app/services/`)
- `pdf_parser.py` – best-effort extraction from invoice PDFs; manual review is the fallback
- `storage.py` – `Storage` protocol with `LocalStorage` and `BlobStorage` (see below)
- `arca_scraper.py` – parses ARCA's public Monotributo category table
- `windows.py` – the Monotributo windows (exclusión, recategorización) and Argentina's date; the single source every report uses
- `monotributo_status.py` – the windows judged against the category tables: exclusion vs K, projected category, annualization, headroom
- `report_summary.py` – the per-window summary shared by the Excel and the ZIP README
- `excel_report.py`, `zip_export.py` – exports for the accountant
- `templates.py` – which client fields each invoice type needs (E: country, tax ID abroad, address, language; C: document with its check digit, IVA condition)
- `issue_check.py` – the Monotributo check before issuing: the rolling total with the new invoice against K (pending invoices counted), the projected category, and what is left of each; for a credit note, the same figures without the invoice it cancels
- `invoice_pdf.py` – the PDF of an issued invoice or credit note (reportlab, deterministic, IBM Plex Sans from `fonts/`) with ARCA's QR code
- `fx_reference.py` – the dólar MEP quote for showing amounts in US$ (dolarapi.com, ArgentinaDatos as fallback), stored append-only in `fx_reference_rate`
- `arca/` – ARCA web services: `transport.py` (endpoints, TLS, timeouts; network failures come back as outcomes, not exceptions), `request_log.py` (redacted audit trail in `arca_request_log`), `health.py` (checks that need no certificate), `credentials.py` (the certificate and key, checked together), `soap.py` (zeep writes and reads the messages, `transport.py` sends them), `wsaa.py` (login), `tickets.py` (the current access tickets), `wsfe.py` and `wsfex.py` (Factura C and E and their notas de crédito: build, send, judge the answer, find a voucher, ARCA's rate), `authorization.py` (what an answer means: authorized, rejected or unknown), `environment.py` (the active environment; PRODUCCION is refused), `issuance.py` (the issuing protocol below), `credit_note.py` (the credit note of an issued invoice: preview and issue, on the same protocol), `last_numbers.py`, `codes.py` (ARCA's countries, languages, document types and IVA conditions, kept in `codes.json`)

Exchange rates of invoices are entered and snapshotted per invoice. The MEP quote is a separate, display-only reference: US$ figures are ARS ÷ the latest stored quote and never feed invoices, windows or exports (DATA_MODEL.md §11).

### Outbound HTTP
Three kinds of calls leave the backend, all on explicit user paths and never at startup: the ARCA category page (the "Actualizar desde ARCA" button), ARCA's web services ("Probar conexión" and "Consultar" in Ajustes, and the issuing screens; "Emitir factura" asks for the last number when a template is chosen, to say whether ARCA answers, because ARCA's own health check can say OK while that question times out; `ARCA_ENABLED=false` turns them off, as tests and the e2e stack do) and the dollar quote (at most once an hour, when a page with the ARS/US$ switch asks for it; `FX_FETCH_ENABLED=false` turns it off, as tests and the e2e stack do). A failed quote fetch falls back to the last stored quote.

ARCA's production invoice host offers a 1024-bit Diffie-Hellman key that OpenSSL refuses ("dh key too small"). Calls to ARCA use their own TLS context without DHE ciphers, which avoids that key and keeps the default security level and every certificate check. No other call uses that context.

### Logging in to ARCA
1. Tevildo signs a short request with its private key and sends it to WSAA, with the certificate. WSAA answers with an access ticket (token + signature), valid about 12 hours for one service.
2. The ticket is kept in `arca_access_ticket` and sent with every question to the invoice services.

- **One login at a time.** WSAA refuses a second login soon after the first (`coe.alreadyAuthenticated`), so a Postgres transaction lock makes functions wait for each other. The ticket and the log of its call are committed together, because a commit in between would release the lock. It is a transaction lock because Neon's pooler doesn't keep session locks.
- **No automatic retries.** A failed login or question is logged and shown; the user decides. The login waits up to 45 s (WSAA has taken 10), since giving up can lose a ticket ARCA already made.
- **A ticket belongs to a certificate.** Changing the certificate asks for a new one; a ticket its service refuses is dropped.
- **Separate certificates** for local and preview, so one's login doesn't block the other's. Production has none until Phase 9.
- Tickets are stored unencrypted: in homologación they can't issue anything real. Revisit in Phase 9. `copy_data` leaves them out, and the backup doesn't include them.
- The service descriptions (WSDL) are in the repository, so a call doesn't depend on downloading them. They come from homologación; addresses always come from `transport.py`.

### Issuing an invoice
ARCA numbers invoices in sequence per type and punto de venta, and an authorized invoice can't be taken back (only cancelled with a credit note). A request whose answer is lost may or may not have been authorized. So the protocol never guesses and never retries (`services/arca/issuance.py`):

1. **Preview.** The next number (ARCA's last + 1), for E ARCA's rate of the business day before the invoice date (`FEXGetPARAM_Ctz`, walking back over days without one), the ARS total, the service period and payment date, the Monotributo check, and whatever blocks issuing.
2. **Confirm.** The request carries the number and rate the user saw; if either moved, nothing is sent. Past K needs an explicit acknowledgement; missing issuer data refuses.
3. **Record, then send.** An `arca_issuance` row in `pending` ("about to issue number N") is committed first. A partial unique index allows one unresolved issuance per sequence, so a second one fails right there. Then `sent_at` is set by a conditional update: only the request that wins it sends, once, with a 60 s read timeout. For E, the request Id is max(ARCA's last Id, any Id Tevildo used) + 1, and a unique index stops reuse: resending an Id makes ARCA answer the earlier request.
4. **Judge the answer.** Approved with a CAE → `authorized`. Rejected (including a refused ticket, which is dropped) → `rejected`, and the number is free. A timeout, a lost connection, a SOAP fault, ARCA's internal errors (500, 501, 502, 505) or an answer about another invoice → `unknown`, and the sequence stays blocked.
5. **Resolve.** "Consultar a ARCA" (at least 2 minutes after sending) asks ARCA for that number (`FECompConsultar` / `FEXGetCMP`) and the last number (plus `FEXGetLast_ID`, recorded only). The same invoice with a CAE → `authorized`. Not there and the last number below N → `not_issued`. Anything else → `conflict`: the sequence stays blocked until a later check settles it, or the user dismisses it with a note. A `pending` row never sent resolves to `not_issued` without asking ARCA, and its sender can no longer claim it.
6. **Complete.** An authorized issuance becomes a locked invoice (`status = ISSUED`, `fx_source = ARCA`, `fx_date` = the day ARCA's rate is from, the environment), with its PDF stored at `invoices/YYYY/MM/<issuance id>.pdf`. If storing fails the CAE is kept and "complete" finishes it later; it is idempotent.
7. **Read back.** Right after the CAE, Tevildo asks ARCA once to show the invoice (`FEXGetCMP` / `FECompConsultar`) and compares it with what it sent: type, punto de venta, number, date, client, currency, total, rate, CAE. The same → "Verificada en ARCA". ARCA didn't answer → "No se pudo verificar"; the invoice is valid all the same, and "Verificar en ARCA" asks again (`/verify`, a read, as often as wanted). Something differs, or ARCA doesn't show it → "No coincide con ARCA", with the differing fields side by side, for a person to look at. What stands is the last read ARCA answered: a later one it doesn't answer is shown next to it and never hides a difference. The read-back never edits or removes anything, and never sends an invoice. Resolving an unknown result counts as its read-back.

Every call is in `arca_request_log` (without token and sign) and every check in the issuance's `arca_result_json`. The PDF is rebuilt from the issuance's `printed` snapshot, so it matches byte for byte. Homologación invoices say "COMPROBANTE DE PRUEBA – SIN VALIDEZ FISCAL". `environment.py` makes the code refuse PRODUCCION, before any call or row, until Phase 9.

The PDF shows what ARCA's own shows, in the same places (letter box with the type code, issuer, client, item, totals, CAE and QR), set in IBM Plex Sans. The two font files are in `services/fonts/` (SIL Open Font License) and are embedded as subsets; reportlab subsets them the same way every time, which a test checks. When a long description leaves no room above the CAE, the totals and the CAE go on a second page with the same heading.

**The screens** (`frontend/app/invoices/`):

- `issue/`: template, date and amount on the left; "Vista previa" asks the API and draws the invoice as it would be issued (`components/issue-preview.tsx`), with the Monotributo check under it, each figure on its own scale: the rolling total against K, and the recategorization total on the category ladder (A to K), with what is left before K and before the projected category moves up. Changing any input drops the preview. "Emitir" opens a confirmation that says exactly what will be sent; it says when the invoice moves the projected category (information only), and past K it also needs a checkbox. The request is sent once: if no answer reaches the browser, the page doesn't retry and points to Emisiones.
- `issuances/[id]/`: the result, one page per issuance, whatever the outcome: authorized (CAE, links to the invoice and its PDF, and the read-back: verified, not verified with "Verificar de nuevo", or the differences with ARCA), rejected (ARCA's words; the number is free), no answer ("Consultar a ARCA", disabled until `resolve_after`), conflict (what was sent beside what ARCA has; re-check, or dismiss with a note) and PDF missing ("Completar").
- `issuances/[id]/cancel/`: "Anular con nota de crédito", reached from an issued invoice or its issuance. The invoice on the left with the only thing to choose, the date; the preview arrives by itself and draws the credit note as a comprobante naming the invoice it cancels, with the Monotributo figures without that invoice. Then the same confirmation and the same single send; the result is the credit note's own issuance page.
- `issuances/`: every issuance, invoices and credit notes, the unresolved ones first. Facturas shows a banner while one is unresolved.

An invoice issued in homologación carries a "Prueba" badge everywhere it is listed. Test invoices are not filtered out of the Monotributo totals (decided for Phase 8: the local and preview databases are test data).

### Credit notes
A nota de crédito is a row of `invoice` (`document_kind = 'credit_note'`, `cancels_invoice_id`), so it reuses the PDF storage, the lock, the lists and the exports (DATA_MODEL.md §6). It gets there in one of two ways: issued by Tevildo, for an invoice Tevildo issued (below), or made on ARCA's website and uploaded as a PDF, for every other invoice:

- **Parser** (`services/pdf_parser.py`): the type code tells the kind (3, 8, 13, 21 are credit notes A, B, C, E) and "Fac. E: 00002-00000003" names the invoice it cancels. Neither feeds the confidence score. The upload saves the kind right away (and nothing else from the parser): a credit note left as an invoice could be locked as income, while as a credit note it can't be locked until it is linked. The user can change it on the review page.
- **Review page**: "Documento" (factura / nota de crédito) and "Factura que anula", prefilled when the named invoice is in Tevildo. The API (`api/invoices.py`) refuses a link to another credit note, to an invoice that already has one, or to itself.
- **Lock** (`services/invoice_rules.py`): the credit note needs its invoice, already locked, of the same type and currency, for the same amount in the document's currency (full cancellations only), and a date not before the invoice's. Locking it is what cancels the invoice.
- **Totals** (`services/windows.py`, `window_totals`): the one place that decides how the pair counts; the status, the pre-issue check, the Excel, both ZIPs, `copy_data` and `verify_deployment` go through it. The rule and its edge cases are in DATA_MODEL.md §7, decision 5.
- **Screens**: the invoice shows "Anulada" and links to its credit note, the credit note links back; each window on Resumen says how many invoices were cancelled. In the Excel, the pair shows as "Anulada" / "Anula" with each other's number; PDFs of credit notes are named `NC-<number>` in the ZIPs.

**Issued through ARCA** (`services/arca/credit_note.py`, homologación only like every issue). The credit note is a second `arca_issuance` (`document_kind = 'credit_note'`, `cancels_issuance_id`) that goes through the steps of "Issuing an invoice" and shares its last one before ARCA (`record_and_send`): number reserved first, sent once, an unknown answer settled only by "Consultar a ARCA" (which also requires the same cancelled invoice: a credit note for another one is a conflict), read back after the CAE. What is its own:

- **Nothing is typed.** Client, item, currency and amount are copied from what was sent for the invoice (`request_json.arca`), so a cancellation is always whole. Only the date is chosen: today or earlier inside ARCA's window (E 5 days, C 10), never before the invoice, and for C not before the last nota de crédito C of that punto de venta.
- **The requests.** E (WSFEXv1 type 21) carries the invoice's own rate (rule 2053; ARCA isn't asked for one), names the invoice in `Cmps_asoc` with the issuer's CUIT (2031), sends `Permiso_existente` empty (1550) and leaves out `CanMisMonExt` (1605), `Fecha_pago` (1673) and `Forma_pago`. C (WSFEv1 type 13) names the invoice in `CbtesAsoc` with its date (10197, 10040), and its `FchVtoPago` is the credit note's own date (10049, 10036).
- **Sequences.** Types 21 and 13 are numbered apart from 19 and 11, so the uniqueness indexes include the kind: an unresolved credit note blocks credit notes on its punto de venta, not invoices, and the other way round. The WSFEX request Id is one sequence for both and is never reused.
- **One per invoice.** A partial unique index on `cancels_issuance_id` covers pending, unknown, conflict and authorized; a rejected or not-issued attempt frees the invoice. While one is live, an uploaded credit note can't be linked to that invoice (`api/invoices.py`), and an invoice with an uploaded credit note isn't cancelled again.
- **Refused before anything is sent:** an issuance that isn't an authorized invoice with its PDF stored, one of another environment or another CUIT, an invoice that already has a credit note. An invoice whose read-back differs from ARCA is a warning in the preview, not a refusal: the credit note repeats what Tevildo sent.
- **The check** (`issue_check.check_cancellation`) shows the Monotributo figures without the invoice, by the counting rule above. There is nothing to acknowledge: a credit note only lowers the totals. If K was passed on an earlier day, a later credit note doesn't undo it, and the preview says so, like Resumen.
- **Completing** saves the credit note as a locked row of `invoice` linked to the cancelled one, with the invoice's FX snapshot. From there "Anulada", the links, the totals and the exports are the ones of an uploaded credit note. The read-back also compares the invoice ARCA has associated.
- **The PDF** says "NOTA DE CRÉDITO" (COD. 021 / 013), names the invoice under "Comprobante que anula" and carries ARCA's QR with its own type. It leaves out what ARCA wasn't told: the payment method, and for E the payment date and the same-currency legend.

---

## 🗄️ Persistence Strategy

### Database
- PostgreSQL (psycopg 3), the same major version locally and on Neon
- Chosen for: a free managed tier, serverless-friendly connections, and parity between dev and prod
- The schema conventions (UUID strings, ISO date strings, exact `NUMERIC` money) come from the original SQLite design and are kept as is; see `DATA_MODEL.md`
- Data moves between databases with `scripts/copy_data.py` (legacy SQLite → local Postgres, local → Neon + Blob): values are copied verbatim and every row (except ARCA access tickets, which aren't copied), the all-time and per-window locked totals and every PDF hash are verified before the copy commits

### File storage
- Invoice PDFs are stored outside the database, behind `get_storage()`
- The key is `stored_file.relative_path` (`invoices/YYYY/MM/<uuid>.pdf`), identical for both backends
- Objects are write-once (never overwritten); an object is deleted only when its invoice is deleted, after the database commit
- Every read is checked against `stored_file.sha256`; a mismatch is an error, never served
- Blob objects are private and only reachable through the authenticated API

---

## 🛡️ Hardening

- Uploads: max 4 MB (below Vercel's request body limit), must start with `%PDF-`
- Write endpoints: Pydantic schemas with types, lengths, bounds and real date validation
- Errors: one JSON shape (`{"detail": ...}`); unhandled errors return a generic 500 and are logged server-side; no stack traces or storage paths reach clients
- Security headers on every response (`nosniff`, `Referrer-Policy`, `X-Frame-Options`) and `Cache-Control: no-store` on the API
- API docs (`/docs`) only when `DEBUG` is on

---

## 🔄 Invoice Processing Flow

1. User uploads PDF (stored first, then the database row)
2. Invoice record created (`UPLOADED`)
3. PDF parsing executed; every attempt is logged in `invoice_parse_attempt`
4. If successful → `PARSED`
5. If ambiguous/missing fields → `NEEDS_REVIEW`
6. User confirms or edits extracted data, and saves
7. Invoice locked for reporting (irreversible: no edit, no delete). Only a complete, saved invoice can be locked; the confirmation shows the exact values being locked

An invoice issued through ARCA skips these steps: it is created `ISSUED` and already locked (see "Issuing an invoice").

---

## 📈 Monotributo Logic

- Category tables are immutable once created
- New regulatory changes are represented as new versions
- A new version is created only when ARCA's limits change; it starts at ARCA's "Valores de aplicación desde" date and closes the previous one
- Two windows, as the law defines them (`services/windows.py`, details in `DATA_MODEL.md` §7):
  - **Exclusión** (rolling 12 months up to each income) against category K of the table in force that day; the only figure that raises warning/danger
  - **Recategorización** (12 closed calendar months at each June 30 / December 31) giving a projected category and headroom, annualized while activity is under 12 months; information, never an alert
- Only locked invoices make up the totals; unlocked ones are shown as pending. Money is Decimal end to end
- Dashboard, Excel, accountant ZIP, `copy_data` and `verify_deployment` all call the same service, so they can't disagree
- Seeding from ARCA is an explicit user action (no network calls at startup)

---

## 🧪 Testing

- **Unit and integration (pytest, `make test`)**: services, parser, ARCA scraper (offline fixture), storage contract, auth and hardening, API flows against a real Postgres (`tevildo_test`), and a migration check that the Alembic head matches the models. Each test runs in a rolled-back transaction.
- **End-to-end (Playwright, `make e2e`)**: login, upload → lock, and the responsive layouts (phone and tablet viewports, the ARS/US$ switch), on an isolated compose stack with its own database (`tevildo_e2e`), rebuilt on every run with a seeded MEP quote.

## 🎨 User Interface

- All Spanish (Argentine voseo), sentence case. One family (IBM Plex Sans), tabular figures for money.
- A paper-and-ink palette with one celeste for interaction and "your category"; status colors (ok, atención, peligro) only for the exclusion window, the only real alert.
- Responsive from 360 px: a top bar from `md` up, a bottom tab bar below. Upload is a dialog on desktop and a bottom drawer on phones. The invoice PDF is inline from `lg` up and opens in a new tab below.
- Feedback through toasts (sonner) for actions and inline alerts for errors; skeletons while loading.

---

## 🚀 Future Extensions (Non-Blocking)

- TOTP second factor and login rate limiting (Phase 9)
- Advanced projections and simulations

---

## ❌ Explicitly Avoided

- Microservices
- Event-driven infrastructure
- Paid infrastructure
- Over-automation of fiscal decisions (every issued invoice is confirmed by the user)

---

## ✅ Summary

Tevildo prioritizes correctness, clarity, and durability over scale.

It is intentionally small, explicit, and controllable — a tool that helps its owner think clearly about their numbers, not hide them.
