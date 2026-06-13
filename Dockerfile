# ---- syntax=docker/dockerfile:1 ----
FROM python:3.12-slim

LABEL org.opencontainers.image.title="Sports Collecting Platform"
LABEL org.opencontainers.image.description="Multi-sport data collection & betting analytics"

# System dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    cron \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Python dependencies (layer caching)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Application code
COPY . .

# Env defaults
ENV SPORTS_DATABASE_URL=postgresql://sports:sports@postgres:5432/sports
ENV PYTHONUNBUFFERED=1

# Create data directories
RUN mkdir -p /app/data /app/exports

# Entrypoint
COPY docker-entrypoint.sh /docker-entrypoint.sh
RUN chmod +x /docker-entrypoint.sh

ENTRYPOINT ["/docker-entrypoint.sh"]
