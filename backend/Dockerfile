FROM python:3.14.2-slim

# Set working directory in container
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    tesseract-ocr \
    sqlite3 \
    && rm -rf /var/lib/apt/lists/*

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
