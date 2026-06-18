#!/usr/bin/env bash
# docker-entrypoint.sh — Setup DB, then start the ETL scheduler or custom command.
set -euo pipefail

echo "=== Sports Collecting Platform ==="
echo "Database: ${SPORTS_DATABASE_URL:-sqlite:///sports.db}"

# ---- Phase 1: PostgreSQL readiness ----
if [[ "${SPORTS_DATABASE_URL:-}" == postgresql://* ]]; then
    echo "Waiting for PostgreSQL …"
    until python -c "from sqlalchemy import create_engine; engine=create_engine('${SPORTS_DATABASE_URL}'); engine.connect().close()" 2>/dev/null; do
        sleep 2
    done
    echo "PostgreSQL is ready."
fi

# ---- Phase 2: DB migrations (skip if --skip-setup passed) ----
SKIP_SETUP=0
ARGS=()
for arg in "$@"; do
    if [ "$arg" = "--skip-setup" ]; then
        SKIP_SETUP=1
    else
        ARGS+=("$arg")
    fi
done

if [ "$SKIP_SETUP" -eq 0 ]; then
    echo "Running database setup …"
    python scripts/setup_db.py --database "${SPORTS_DATABASE_URL:-sqlite:///sports.db}"
else
    echo "Skipping database setup (--skip-setup)."
fi

# ---- Phase 3: Start workload ----
if [ ${#ARGS[@]} -eq 0 ]; then
    echo "Starting ETL scheduler …"
    exec python -m pipelines.etl_schedule
else
    echo "Running: ${ARGS[*]}"
    exec "${ARGS[@]}"
fi
