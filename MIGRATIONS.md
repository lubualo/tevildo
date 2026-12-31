# 🧬 Tevildo – Database Migrations Strategy

This document defines **how schema changes are made safely** in Tevildo.

Even though the app is single-user, migrations are mandatory: the same chain builds the local database, the test databases and production (Neon).

---

## Tooling

- **SQLAlchemy 2.1** – ORM & metadata
- **Alembic** – schema migrations
- **PostgreSQL 18** – execution target (Docker locally, Neon in production), driver psycopg 3
- **Docker Compose** – the standard way to run migrations consistently

---

## Core Rules (Non-Negotiable)

1. **All schema changes go through migrations**
2. **Never edit a committed migration**
3. **No manual `ALTER TABLE` on user databases**
4. **Backward compatibility is preferred over rewrites**
5. Migrations must keep Tevildo **audit-safe**

---

## Migrations are an explicit step

The app never migrates on startup: production runs as serverless functions, where every cold start would race to migrate. Instead:

- **Locally:** the one-shot `migrate` compose service runs `alembic upgrade head`. `make up` starts it before the backend (`depends_on: service_completed_successfully`), and `make migrate` runs it on demand.
- **On Vercel (production and preview):** the backend's build runs `scripts/vercel_build.py`, which applies `alembic upgrade head` to that environment's Neon branch over the direct URL (`DATABASE_URL_UNPOOLED`), holding a Postgres advisory lock so overlapping builds take turns. A failed migration fails the build and nothing is deployed. A merge to `main` therefore migrates production; a pushed branch migrates the preview branch.

Because the new schema goes live a moment before the new code, and an instant rollback in Vercel brings back old code without undoing the schema, every migration must be **backward compatible**: the previous release must keep working against the new schema (add columns as nullable, backfill, and only drop or rename in a later release). One known gap: a release from before step 8.5's second part doesn't know `arca_issuance.document_kind`, so its "Completar" and "Consultar a ARCA" would turn an unfinished credit note into a locked invoice. Before rolling back past `c7e1a2f4b9d3`, settle and complete every credit note in Emisiones. For a risky migration, take a Neon branch of `main` first; Neon's point-in-time restore is the way back.

---

## Migration Workflow

1. Modify SQLAlchemy models in `backend/app/models/`
2. Generate the migration:
   ```bash
   make migration msg="describe change"
   ```
3. Review generated operations **manually** (autogenerate misses renames, server defaults and data moves)
4. Apply locally:
   ```bash
   make migrate
   ```
5. Run `make test`. `tests/test_migrations.py` applies the whole chain to an empty database and fails if the result differs from the models (no drift).
6. Commit the migration file

### Without Make
```bash
docker compose run --rm migrate                                            # upgrade head
docker compose exec backend alembic revision --autogenerate -m "describe change"
docker compose exec backend alembic current                                # show revision
```

### Configuration
- Alembic reads the database through the app settings (`alembic/env.py`): `DATABASE_URL_UNPOOLED` when set (Neon's direct connection), otherwise `DATABASE_URL`. Locally only `DATABASE_URL` is set, so it targets the same database as the app.
- Tests pass their own connection to Alembic (`config.attributes["connection"]`), so the suite migrates `tevildo_test`, never the dev database.

---

## Naming Conventions

- One logical change per migration
- Message format:
  - `add_invoice_parse_attempt`
  - `add_fx_snapshot_fields`

Migration files are immutable history.

---

## History: SQLite-era migrations

The chain up to `ab6d185db69d` was written while Tevildo ran on SQLite and uses Alembic batch operations (copy-and-rename table rebuilds). Batch mode emits plain `ALTER TABLE` on Postgres, so these revisions run unchanged there; they stay as they are (rule 2).

New migrations target Postgres only. Postgres supports `DROP COLUMN` and most `ALTER TABLE` forms directly; there is no need for batch mode.

### Moving legacy data

A database created by the SQLite version is moved with a one-time copy, not a migration:

```bash
make copy-sqlite                  # backend/data/app.db -> Postgres
make copy-sqlite args="--verify-only"
```

Moving the local data into a deployment (Neon + Blob) uses the same tool, `scripts/copy_data.py`, through `make copy-data` (see `DEPLOY.md`, "Moving the data").

`scripts/copy_data.py` requires both sides to be at the same Alembic revision and refuses a non-empty target. A read-only pre-flight also requires every invoice to be complete (the lock rule) and every source PDF to match its SHA-256. It uploads PDFs write-once and re-hashes each one read back from the target, then copies every value verbatim in one transaction that commits only if every row, the all-time and per-window locked totals, and every PDF read through the target storage match.

---

## Data Safety Principles

- Migrations must be **data-preserving by default**
- Destructive changes require:
  - explicit comment
  - migration doc note
  - ideally a safe fallback path
- On Neon, take a branch (instant copy) before running a risky migration in production

---

## Version Control

- Migrations live in the repository (`backend/alembic/versions/`)
- The database schema is **code, not data**
- A fresh clone must reach the same schema via migrations

---

## Downgrades

- Downgrades are supported **only when safe**
- If data loss is unavoidable, downgrade should:
  - raise an exception, or
  - be explicitly documented

---

## Philosophy

Migrations exist to protect:
- historical invoices
- auditability
- your future self

A broken migration is worse than no feature.

When in doubt: **add a new column, don’t rewrite history**.
