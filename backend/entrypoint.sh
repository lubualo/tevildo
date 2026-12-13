#!/bin/bash
set -e

# Migrations are an explicit step (see the `migrate` service in docker-compose.yml).
echo "Starting Tevildo..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
