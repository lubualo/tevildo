# 🚀 Tevildo – Deployment Runbook

How Tevildo runs on Vercel, and the exact commands to set it up and operate it. Everything fits free tiers: Vercel Hobby, Neon Free, Vercel Blob (Hobby usage).

> Commands that need your Vercel or Neon login are run by you. Secret values are always pasted at a prompt, never typed into a command line, never echoed, never committed.
> The Vercel account also holds other projects (Panthra): every command here targets the **`tevildo`** project only.

---

## Topology

| | Production | Preview (PR branches) | Local (`make up`) |
|---|---|---|---|
| App | `https://<project>.vercel.app` | `https://<project>-git-<branch>-….vercel.app` (Vercel login + app login) | http://localhost:3000 |
| Frontend | Next.js service (`frontend/`) | same | Next dev server in Docker |
| Backend | FastAPI service (`backend/`, `app.main:app`), region `gru1` | same | uvicorn in Docker |
| Database | Neon project (`aws-sa-east-1`), branch `main` | Neon branch `preview` (never a copy of production data) | Postgres 18 in Docker |
| PDFs | private Blob store `tevildo-pdfs` | private Blob store `tevildo-pdfs-preview` | `backend/data/invoices` |
| Migrations | Vercel build of the backend service | Vercel build (preview database) | `migrate` compose service |

`vercel.json` (repo root) declares the two services and routes `/api/*` to FastAPI and everything else to Next.js, on one domain. The browser never talks to another origin, and the session cookie stays first-party.

### Environment variables

| Variable | Production | Preview | Set by |
|---|---|---|---|
| `DATABASE_URL` | Neon `main`, pooled | Neon `preview`, pooled | Neon integration (prod) / you (preview) |
| `DATABASE_URL_UNPOOLED` | Neon `main`, direct | Neon `preview`, direct | Neon integration (prod) / you (preview) |
| `BLOB_READ_WRITE_TOKEN` | token of `tevildo-pdfs` | token of `tevildo-pdfs-preview` | Vercel, when the store is created and connected |
| `STORAGE_BACKEND` | `blob` | `blob` | you |
| `TEVILDO_USERNAME`, `TEVILDO_PASSWORD_HASH` | same values in both | | you (sensitive) |
| `SESSION_SECRET` | own value | own value (different) | you (sensitive) |
| `ARCA_CUIT`, `ARCA_CERT_B64`, `ARCA_KEY_B64` | **not set** until Phase 9 | the `tevildopreview` certificate | you (sensitive) |

`DEBUG` and `COOKIE_SECURE` are left unset (defaults: off and on). The backend refuses to start without valid login variables.

---

## How migrations run

`backend/pyproject.toml` declares a build step for the FastAPI service:

```toml
[tool.vercel.scripts]
build = "python -m scripts.vercel_build"
```

On every production or preview build, after dependencies are installed and before the deployment goes live, `scripts/vercel_build.py`:

1. refuses to run unless `VERCEL=1`, `VERCEL_ENV` is `production` or `preview`, and `DATABASE_URL_UNPOOLED` is set (DDL never goes through the pooler);
2. takes a Postgres advisory lock, so concurrent builds of the same environment run one after the other;
3. runs `alembic upgrade head` in one transaction and logs `revision before -> after`;
4. exits non-zero on any error, which fails the build: **nothing is deployed** and, Postgres DDL being transactional, no partial schema is left.

Migrations never run at function startup. Consequences to keep in mind:

- **Migrations must stay backward compatible** (MIGRATIONS.md rule 4): the schema is upgraded slightly before the new code goes live, and stays upgraded if a later build step fails or a deployment is rolled back.
- **Merging to `main` migrates production.** Review a migration before merging the PR that contains it.
- **Preview builds of unmerged branches migrate the preview database.** If an abandoned branch leaves it at an unknown revision, reset it: empty it as in "Resetting the preview data" below.
- **Rollback:** Vercel's instant rollback restores code, not schema. Before rolling back to a release from before step 8.5's second part (issuing credit notes), settle and complete every credit note in Emisiones: that release would finish one as an invoice. To restore data, use Neon's point-in-time restore, or a branch taken before a risky migration.

---

## One-time setup

Run from the repo root (`C:\dev\tevildo`) with Vercel CLI 54 or later, logged in (`vercel login`).

**Keep the account organized.** It holds more than one project (the Panthra team, and possibly more personal projects later). Tevildo lives in the personal Hobby scope `lucas-projects-74d19e52`, every resource is prefixed `tevildo`, and every command names its scope explicitly:

| Resource | Name |
|---|---|
| Vercel project | `tevildo` |
| Neon database (Marketplace resource) | `tevildo-db` (Neon project `rapid-mud-75163195`, Free plan) |
| Neon branches | `main` (production), `preview` |
| Blob stores | `tevildo-pdfs` (Production), `tevildo-pdfs-preview` (Preview) |

**Every resource lives in `gru1` / São Paulo**, next to the functions. Regions cannot be changed after creation, so always pass the region explicitly (`-m region=gru1`, `--region gru1`).

### 0. Plan check (done 2026-12-13)

The personal scope is on **Hobby** (no trial). Services is "available in Beta on all plans"; Hobby includes 1,000,000 service-to-service requests, which Tevildo does not use (the browser reaches each service through rewrites). Neon Free and Blob's Hobby allowance cover the rest. Note that Services is still in Beta.

### 1. Create and link the project (no deploy)

```bash
vercel project add tevildo --scope lucas-projects-74d19e52
vercel link --yes --scope lucas-projects-74d19e52 --project tevildo
```

This writes `.vercel/project.json` (gitignored) so later commands target `tevildo`. In the project settings, the Root Directory must stay the repo root (where `vercel.json` lives).

### 2. Neon (Production)

```bash
vercel integration add neon --name tevildo-db --plan free_v3 -m region=gru1 -m auth=false -e production --no-env-pull --scope lucas-projects-74d19e52
```

- `--plan free_v3`: Neon Free, no payment method.
- `-m region=gru1`: São Paulo. Without it the CLI silently picks `iad1`, and the region can never be changed.
- `-m auth=false`: no Neon Auth add-on (it is on by default and adds a `neon_auth` schema plus unrelated env vars).
- `-e production`: Production only; Preview gets its own branch below.

This sets `DATABASE_URL` (pooled), `DATABASE_URL_UNPOOLED` (direct) and the `PG*` / `POSTGRES_*` variables for Production.

Then, in the Neon console (Vercel dashboard → Storage → the Neon database → Open in Neon):

1. Create a branch named **`preview`** from `main` **now, while `main` is still empty**, with **no expiration** (the console may preset one; the branch Overview must say "Expires: Never", or Neon deletes it and every preview loses its database).
2. Copy its pooled connection string (host contains `-pooler`) and its direct one.

Add them to Preview (each command prompts for the value):

```bash
vercel env add DATABASE_URL preview --sensitive
vercel env add DATABASE_URL_UNPOOLED preview --sensitive
```

### 3. Blob stores

```bash
vercel blob create-store tevildo-pdfs --access private --region gru1 --environment production --yes --scope lucas-projects-74d19e52
vercel blob create-store tevildo-pdfs-preview --access private --region gru1 --environment preview --yes --scope lucas-projects-74d19e52
```

Each store is connected to one environment with its own `BLOB_READ_WRITE_TOKEN` (encrypted env var); the token identifies its store, so Preview can never reach production PDFs. The CLI also refreshes the gitignored `.env.local` with a development OIDC token; nothing uses it.

### 4. Login and app settings

The username is the same everywhere; the password and session secret are per environment:

| Environment | Password |
|---|---|
| Local (`backend/.env`) | anything; the app is only reachable on `127.0.0.1` |
| Preview | may be simple: previews also sit behind your Vercel login and hold only throwaway data |
| Production | strong (at least 12 characters; a four-word passphrase is fine): it is on the public internet |

Generate the values with:

```bash
make auth-setup
```

It prints `TEVILDO_USERNAME`, `TEVILDO_PASSWORD_HASH` and `SESSION_SECRET`. Paste only the values, **without the single quotes** (the backend also strips surrounding quotes and spaces, but not a `NAME=` prefix; with a malformed hash the API refuses to start and every `/api` call returns 500, logged as `TEVILDO_PASSWORD_HASH must be an argon2 hash`):

```bash
vercel env add TEVILDO_USERNAME production --sensitive
vercel env add TEVILDO_USERNAME preview --sensitive
vercel env add TEVILDO_PASSWORD_HASH production --sensitive
vercel env add TEVILDO_PASSWORD_HASH preview --sensitive
vercel env add SESSION_SECRET production --sensitive
```

Preview gets its own session secret, so a preview cookie never works in production:

```bash
docker compose run --rm --no-deps backend python -c "import secrets; print(secrets.token_urlsafe(48))"
vercel env add SESSION_SECRET preview --sensitive
```

Storage backend (not secret):

```bash
vercel env add STORAGE_BACKEND production --value blob --no-sensitive --yes
vercel env add STORAGE_BACKEND preview --value blob --no-sensitive --yes
```

Check (names only, no values):

```bash
vercel env ls
```

### 5. ARCA certificates

ARCA recognizes Tevildo by a certificate (like an ID card) and a private key (the signature that proves the card is yours). There are two, both for ARCA's **test** environment: `tevildolocal` for this computer and `tevildopreview` for the Vercel previews. With one shared certificate, logging in from one place could block the other for some minutes.

The key never leaves your computer except as a Vercel secret. Don't paste `.key` or `.env` files anywhere else. Everything is kept in `backend/data/arca/`, which Git ignores.

**Once: turn on WSASS**, ARCA's site for test certificates. Log in at arca.gob.ar with your own clave fiscal (level 2 or higher; a company's doesn't work).

1. Administrador de Relaciones de Clave Fiscal → Adherir servicio → ARCA → Servicios Interactivos → **WSASS - Autogestión Certificados Homologación** → Confirmar.
2. Log out and back in: WSASS appears in Mis Servicios.

**For each certificate** (shown for `tevildolocal`; then repeat with `tevildopreview`):

1. Create the key and the request. It asks for your CUIT:
   ```powershell
   make arca-cert name=tevildolocal
   ```
2. Copy the request to the clipboard (it isn't secret):
   ```powershell
   Get-Content backend\data\arca\tevildolocal.csr | Set-Clipboard
   ```
3. In WSASS → **Nuevo Certificado**: "Nombre simbólico del DN" is `tevildolocal`; paste the request in "Solicitud de certificado en formato PKCS10"; press **Crear DN y obtener certificado**. Copy all the text it answers with, from `-----BEGIN CERTIFICATE-----` to `-----END CERTIFICATE-----`.
4. Save it: run this, paste the text and press Enter. It checks that the certificate belongs to the key:
   ```powershell
   make arca-cert-finish name=tevildolocal
   ```
5. In WSASS → **Crear autorización a servicio**, twice: choose `tevildolocal`, your own CUIT as "CUIT representado", and the service `wsfe`; then the same with `wsfex`.

**Use them:**

- Local: add the settings to `backend/.env` and restart.
  ```powershell
  Get-Content backend\data\arca\tevildolocal.env | Add-Content backend\.env
  docker compose up -d backend
  ```
- Preview: copy each value from `backend/data/arca/tevildopreview.env` at the prompt, then redeploy the preview. Never add them to `production`.
  ```powershell
  vercel env add ARCA_CUIT preview --sensitive --scope lucas-projects-74d19e52
  vercel env add ARCA_CERT_B64 preview --sensitive --scope lucas-projects-74d19e52
  vercel env add ARCA_KEY_B64 preview --sensitive --scope lucas-projects-74d19e52
  ```

Certificates can't be deleted from WSASS. To replace one (it expired, or the key was exposed), repeat the steps with a new name, such as `tevildolocal2`.

### 6. Connect Git

```bash
vercel git connect
```

From then on every pushed branch gets a preview deployment and every merge to `main` deploys production.

**The first deployment of a new project is always a production deployment**, whatever the branch. Make sure Production's env vars are ready before the first push, or expect that build to target Production (a failed build deploys nothing).

### Changing a variable

Env vars are read at build time and when functions start, so a change only applies to new deployments. Replace a value, then redeploy the latest deployment of that environment:

```bash
vercel env rm TEVILDO_PASSWORD_HASH preview --yes
vercel env add TEVILDO_PASSWORD_HASH preview --sensitive
vercel redeploy <deployment-url>
```

---

## Resetting the preview data

Preview test data (invoices, PDFs) is disposable. To start from empty:

1. **Database:** Neon console → project `tevildo-db` → branch **`preview`** → SQL Editor:
   ```sql
   DROP SCHEMA public CASCADE; CREATE SCHEMA public;
   ```
   Check the branch selector says `preview` before running it. Never use "Reset from parent": the parent is `main`, which is production data.
2. **PDFs:** Vercel → Storage → **`tevildo-pdfs-preview`** → Browser → select all → Delete.
3. **Schema:** redeploy the latest preview (`vercel redeploy <preview-url>`); its build migrates the empty branch.

---

## Moving the data

The local database and PDFs are copied once into a deployment with `scripts/copy_data.py` (`make copy-data`). It runs in the `ops` container: the source is the local `tevildo` database and `backend/data/` (read-only); the target is only what you give it.

**Before running it:**
- Every local invoice is complete (the pre-flight refuses incomplete ones and lists them); unlocked ones are reported but allowed.
- The target database is migrated (deployed at least once) and **empty**. Don't open the dashboard of that deployment first: its usage widget creates the `user_settings` row, and the copy refuses a non-empty target. If that happened, reset it (as above for preview).

**What it asks for** (hidden input, never printed or saved):
- **Target database URL**: the *direct* connection string. Neon console → `tevildo-db` → the branch (`main` = production, `preview` = preview) → Connect → turn **Connection pooling off** → copy. The script refuses `-pooler` hosts.
- **Blob token**: `BLOB_READ_WRITE_TOKEN` of the target store (Vercel → Storage → the store). The script prints the store id from the token so you can check it: `RMZtWKLBaXWXooN6` is `tevildo-pdfs` (production), `IRc1VPwuPOhQRdc2` is `tevildo-pdfs-preview`.

Instead of typing them, you can set `TARGET_DATABASE_URL` and `BLOB_READ_WRITE_TOKEN` in the shell for that one command, or let Vercel inject them: `vercel env run -e production -- make copy-data …` passes the environment's `BLOB_READ_WRITE_TOKEN` and `DATABASE_URL_UNPOOLED` (used as the target). Variables marked sensitive come through empty, so the script still asks for those (the Preview database URLs are sensitive).

**Steps:**

```bash
make copy-data args="--dry-run"      # read-only pre-flight report: counts, totals, problems
make copy-data                       # same report, then type the target host to confirm
make copy-data args="--verify-only"  # independent re-check, writes nothing
```

The copy uploads PDFs first (write-once; each one is read back and re-hashed), then inserts every row in one transaction that commits only if every row, the all-time locked total and the locked total of every Monotributo window, and every PDF read through the target storage match the source. If it fails, nothing is committed; PDFs already uploaded are verified and reused on the next run.

Rehearse on preview first (reset it, copy, check in the browser, reset it again), then run it against production.

---

## Verifying a deployment

- **Build logs** (Vercel dashboard → Deployments → the build): Python 3.14, "Installing required dependencies from pyproject.toml" (the full list, alembic included), and the migration step (`Migrating preview database <host>/<db>` then `Schema revision: … -> …` or `Schema up to date`).
- **Signed out:** `GET /api/invoices` returns 401; opening `/` redirects to `/login`. Previews also require your Vercel login first, so check them in the browser (`vercel curl`, which bypasses that login, printed nothing on Windows with CLI 54.14.2).
- **Signed in:** dashboard loads; PDFs open; exports download.

### Connection with ARCA

Ajustes → "Conexión con ARCA" → "Probar conexión" asks ARCA's services, test and real, whether they answer this deployment. It needs no certificate, issues nothing, and logs every call in `arca_request_log`. If a service answers locally but times out or refuses the connection from Vercel, ARCA may be blocking Vercel's addresses.

Below it, "Últimas facturas en ARCA de prueba" says until when the certificate works. With a punto de venta, "Consultar" logs in to ARCA's test environment and shows the last Factura E and Factura C numbers it authorized. The first time is slow (a login per service); after that the access tickets last about 12 hours. If ARCA says it gave an access very recently, wait 10 minutes: repeating sooner doesn't help.

### Issuing invoices (test environment only)

Facturas → "Emitir factura" (`/api/issuance`) issues Factura E and C in ARCA's test environment from a template: preview, confirm, result. Every attempt and its outcome is in Facturas → "Emisiones". It needs `ARCA_ENABLED` and the certificate; the code refuses ARCA's real environment until Phase 9, so production, which has no certificate, can't issue anything. Each issued invoice is saved locked, with its PDF marked "COMPROBANTE DE PRUEBA – SIN VALIDEZ FISCAL", and counts in the totals. If an issue ends without an answer, its sequence stays blocked until "Consultar a ARCA" settles it: never issue the same invoice again from ARCA's website meanwhile. An invoice issued this way is cancelled from its page or its issuance ("Anular con nota de crédito"): a nota de crédito for the whole amount, under the same rules and the same test environment.

### Against the local data: `make verify-prod`

After the data copy, compare the deployment with the local database over HTTPS:

```bash
make verify-prod url=https://tevildo.vercel.app user=<production username>
```

`user` defaults to the local `TEVILDO_USERNAME`; pass it when production uses another username. It asks for the deployment's password (hidden) and checks:
- **signed out:** API routes answer 401 and `/`, `/invoices`, `/settings` redirect to `/login`;
- **signed in:** the same invoices with identical fields (amounts, FX snapshot, lock timestamps), every PDF downloaded and matched against its SHA-256, the Monotributo status computed locally by the same service and compared field by field (every window's totals, counts and pending invoices, exclusion vs K, the recategorization projections, the activity start date), the current category table, the Excel summary blocks, and the accountant ZIP (the windows' locked invoices) and backup exports (same PDFs, none listed as missing);
- **after logout:** the session no longer works.

It exits non-zero on any difference. Test invoices issued locally (Phase 8) exist only locally, so once there are any, the invoices and totals differ from production by exactly those. Settings are part of the status, so set the same activity start date (Settings) on both sides first. The usage endpoint (which creates the settings row) is only called once the invoices match, so running it too early can't block the copy.

Production's domain isn't behind Vercel's login (Standard Protection covers previews and deployment URLs only), so it works there directly. Previews are: to check one, enable "Protection Bypass for Automation" in the project settings and export the secret as `VERCEL_AUTOMATION_BYPASS_SECRET` before running it; the script sends it as the `x-vercel-protection-bypass` header.
