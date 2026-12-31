.PHONY: help up down logs shell migration migrate seed db-reset db-inspect db-shell copy-sqlite copy-data verify-prod auth-setup arca-cert arca-cert-finish rebuild test e2e clean

# Default target - show help
help:
	@echo "🐱 Tevildo - Available Commands"
	@echo ""
	@echo "Development:"
	@echo "  make up          - Start all services (with build)"
	@echo "  make down        - Stop all services"
	@echo "  make logs        - Show logs (follow mode)"
	@echo "  make shell       - Open shell in backend container"
	@echo "  make rebuild     - Force rebuild without cache"
	@echo ""
	@echo "Database:"
	@echo "  make migration   - Generate new Alembic migration (requires msg=\"...\")"
	@echo "  make migrate     - Apply pending migrations"
	@echo "  make seed        - Fill an empty local database (Ajustes, categories, test templates)"
	@echo "  make db-inspect  - Show all database tables"
	@echo "  make db-shell    - Open psql shell for database"
	@echo "  make db-reset    - Reset database (destroy + recreate)"
	@echo "  make copy-sqlite - One-time copy of legacy data/app.db into Postgres"
	@echo "  make copy-data   - Copy local data + PDFs to a deployment (args=\"--dry-run\")"
	@echo "  make verify-prod - Compare a deployment with local data (url=https://...)"
	@echo ""
	@echo "Auth:"
	@echo "  make auth-setup  - Generate login credentials for backend/.env"
	@echo ""
	@echo "ARCA:"
	@echo "  make arca-cert        - Create a key and a certificate request (name=tevildolocal)"
	@echo "  make arca-cert-finish - Save the certificate ARCA gave for it (name=tevildolocal)"
	@echo ""
	@echo "Maintenance:"
	@echo "  make clean       - Remove containers, volumes, and build cache"
	@echo "  make test        - Run tests (pytest, against the tevildo_test database)"
	@echo "  make e2e         - Run Playwright end-to-end tests on an isolated stack"

# Start services (the one-shot `migrate` service applies migrations first)
up:
	docker compose up --build

# Stop services
down:
	docker compose down

# Show logs
logs:
	docker compose logs -f backend

# Open shell in backend container (works on Windows/Mac/Linux)
shell:
	docker compose exec backend bash

# Generate new migration (with message)
# Usage: make migration msg="add user table"
migration:
ifndef msg
	$(error msg is required. Usage: make migration msg="your message")
endif
	docker compose exec backend alembic revision --autogenerate -m "$(msg)"

# Apply pending migrations
migrate:
	docker compose run --rm migrate

# Fill what is empty in the local database: Ajustes, the category table (from
# ARCA's page) and two test templates. Made-up data unless
# backend/data/seed.local.json has your own (see scripts/seed_local.py).
seed:
	docker compose exec backend python -m scripts.seed_local

# Reset database - cross-platform version
db-reset:
	@echo "⚠️  WARNING: This will delete all data!"
	@echo "Press Ctrl+C to cancel, or Enter to continue..."
	@pause
	docker compose exec postgres psql -U tevildo -d tevildo -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
	docker compose run --rm migrate

# Clean up everything - ONLY this project's containers/images
clean:
	@echo "🧹 Cleaning up Tevildo containers and volumes..."
	docker compose down -v --remove-orphans
	@echo "🗑️  Removing Tevildo images..."
	docker compose down --rmi local
	@echo "✅ Done! (Only Tevildo resources removed)"

# Inspect database tables
db-inspect:
	docker compose exec postgres psql -U tevildo -d tevildo -c "\\dt"

# Open psql shell for database
db-shell:
	docker compose exec postgres psql -U tevildo -d tevildo

# One-time copy of the legacy SQLite database into the local Postgres
# (refuses a non-empty target). Re-check only: make copy-sqlite args="--verify-only"
copy-sqlite:
	docker compose exec -e TARGET_DATABASE_URL=postgresql+psycopg://tevildo:tevildo@postgres:5432/tevildo backend \
		python -m scripts.copy_data --source-url "sqlite:///file:/app/data/app.db?mode=ro&uri=true" \
		--target-storage local --target-data-dir /app/data $(args)

# Copy the local database and PDFs into a deployed environment (Neon + Blob).
# Pre-flight only: args="--dry-run"; re-check only: args="--verify-only".
# Target: TARGET_DATABASE_URL (or DATABASE_URL_UNPOOLED, e.g. under
# `vercel env run`) and BLOB_READ_WRITE_TOKEN; the script asks for any that
# are unset, hidden. See DEPLOY.md, "Moving the data".
copy-data:
	docker compose --profile ops run --rm ops python -m scripts.copy_data --target-storage blob $(args)

# Generate login credentials (prompts for the password; paste output into backend/.env)
auth-setup:
	docker compose run --rm --no-deps backend python -m scripts.hash_password

# The certificate Tevildo logs in to ARCA with (DEPLOY.md, "ARCA certificates").
# Files go to backend/data/arca/ (gitignored). Usage: make arca-cert name=tevildolocal
arca-cert:
ifndef name
	$(error name is required. Usage: make arca-cert name=tevildolocal)
endif
	docker compose run --rm --no-deps backend python -m scripts.arca_certificate request $(name)

arca-cert-finish:
ifndef name
	$(error name is required. Usage: make arca-cert-finish name=tevildolocal)
endif
	docker compose run --rm --no-deps backend python -m scripts.arca_certificate finish $(name)

# Force rebuild without cache
rebuild:
	docker compose build --no-cache
	docker compose up

# End-to-end tests (Playwright) on an isolated stack: tevildo_e2e database,
# own backend/frontend, fixed test credentials. Never touches dev data.
# Report: frontend/playwright-report/index.html
e2e:
	@# Stop leftovers first: the e2e backend rebuilds its database when it starts
	docker compose --profile e2e stop backend-e2e frontend-e2e
	docker compose --profile e2e run --rm e2e $(args); status=$$?; \
	docker compose --profile e2e stop backend-e2e frontend-e2e; \
	exit $$status

# Run tests (pass extra pytest args via args="...", e.g. args="-m network")
test:
	docker compose exec backend pytest $(args)

# Check a deployment against the local data over HTTPS (asks for the password).
# Usage: make verify-prod url=https://<deployment>.vercel.app [user=<username>]
# (user defaults to the local TEVILDO_USERNAME)
verify-prod:
ifndef url
	$(error url is required. Usage: make verify-prod url=https://<deployment>.vercel.app)
endif
	docker compose --profile ops run --rm ops python -m scripts.verify_deployment --url $(url) $(if $(user),--username $(user))
