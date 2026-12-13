# Python 3.14: newest version the Vercel Python runtime supports (3.12-3.14)
FROM python:3.14.11-slim

# Set working directory in container
WORKDIR /app

# uv: the installer Vercel uses, so local and production read pyproject.toml
# the same way (pinned to the version Vercel's build ran).
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv

# Copy the dependency list first (for better Docker layer caching)
COPY pyproject.toml ./

# Install Python dependencies (dev group included: this image is for local dev/tests only)
RUN uv pip install --system --no-cache -r pyproject.toml --group dev

# Copy application code
COPY . .

# Create data directory for invoice PDFs (local storage backend)
RUN mkdir -p /app/data/invoices

# Make entrypoint executable
RUN chmod +x /app/entrypoint.sh

# Expose port for FastAPI
EXPOSE 8000

# Start app (migrations run in the separate `migrate` compose service)
CMD ["/app/entrypoint.sh"]
