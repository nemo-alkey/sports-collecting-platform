#!/usr/bin/env bash
# docker-entrypoint.sh — Setup DB, then start the ETL scheduler.
set -euo pipefail

echo "=== Sports Collecting Platform ==="
echo "Database: ${SPORTS_DATABASE_URL:-sqlite:///sports.db}"

# Wait for PostgreSQL to be ready
if [[ "${SPORTS_DATABASE_URL:-}" == postgresql://* ]]; then
    echo "Waiting for PostgreSQL …"
    until python -c "from sqlalchemy import create_engine; engine=create_engine('${SPORTS_DATABASE_URL}'); engine.connect().close()" 2>/dev/null; do
        sleep 2
    done
    echo "PostgreSQL is ready."
fi

# Run database migrations (create tables + seed sports)
echo "Running database setup …"
python scripts/setup_db.py --database "${SPORTS_DATABASE_URL:-sqlite:///sports.db}"

# Start the ETL scheduler (foreground)
echo "Starting ETL scheduler …"
exec python -m pipelines.etl_schedule
