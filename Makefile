.PHONY: help up down logs shell migration migrate db-reset db-inspect db-shell copy-sqlite auth-setup rebuild test e2e clean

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
	@echo "  make db-inspect  - Show all database tables"
	@echo "  make db-shell    - Open psql shell for database"
	@echo "  make db-reset    - Reset database (destroy + recreate)"
	@echo "  make copy-sqlite - One-time copy of legacy data/app.db into Postgres"
	@echo ""
	@echo "Auth:"
	@echo "  make auth-setup  - Generate login credentials for backend/.env"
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

# One-time copy of the legacy SQLite database into Postgres (refuses a non-empty target)
# Re-check only: make copy-sqlite args="--verify-only"
copy-sqlite:
	docker compose exec backend python -m scripts.copy_sqlite_to_postgres /app/data/app.db $(args)

# Generate login credentials (prompts for the password; paste output into backend/.env)
auth-setup:
	docker compose run --rm --no-deps backend python -m scripts.hash_password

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
