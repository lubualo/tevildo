# Python 3.14: newest version the Vercel Python runtime supports (3.12-3.14)
FROM python:3.14.11-slim

# Set working directory in container
WORKDIR /app

# Copy requirements first (for better Docker layer caching)
COPY requirements.txt requirements-dev.txt ./

# Install Python dependencies (dev deps included: this image is for local dev/tests only)
RUN pip install --no-cache-dir -r requirements-dev.txt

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
