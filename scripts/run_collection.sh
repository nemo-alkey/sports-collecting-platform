#!/usr/bin/env bash
# scripts/run_collection.sh
# =========================
# Run all sport collectors in order: schedule → odds → results.
#
# Usage:
#   bash scripts/run_collection.sh              # all sports
#   bash scripts/run_collection.sh mlb nrl      # specific sports
#
# Prerequisites:
#   - Virtual environment activated (or python on PATH)
#   - Database set up:   python scripts/setup_db.py
#   - ODDS_API_KEY env var set (optional — odds are skipped if absent)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_ROOT"

PYTHON="${PYTHON:-python}"

# ---------------------------------------------------------------------------
# Helper: run one sport collector
# ---------------------------------------------------------------------------
run_collector() {
    local sport="$1"
    local module="$2"
    local class_name="$3"
    local season="${4:-2026}"

    echo ""
    echo "============================================================"
    echo "  Running $sport collector ($class_name) — season $season"
    echo "============================================================"

    $PYTHON -c "
import sys
sys.path.insert(0, '.')
from core.db_models import create_session_factory
from $module import $class_name

SessionLocal = create_session_factory('sqlite:///sports.db')
session = SessionLocal()
try:
    collector = $class_name(session=session)
    collector.collect_season('$season', store=True)
    print('${sport}: collection complete')
except Exception as exc:
    print(f'${sport}: FAILED — {exc}')
    import traceback
    traceback.print_exc()
finally:
    session.close()
"
}

# ---------------------------------------------------------------------------
# Futures refresh
# ---------------------------------------------------------------------------
run_futures() {
    echo ""
    echo "============================================================"
    echo "  Running antepost futures refresh"
    echo "============================================================"

    $PYTHON -c "
import sys, os
sys.path.insert(0, '.')
from core.db_models import create_session_factory
from core.base_collector import SourceConfig, SourceType
from futures import AntepostFuturesCollector

source = SourceConfig(
    name='odds', source_type=SourceType.API,
    base_url='https://api.the-odds-api.com/v4',
    api_key=os.getenv('ODDS_API_KEY', ''),
)
SessionLocal = create_session_factory('sqlite:///sports.db')
session = SessionLocal()
try:
    afc = AntepostFuturesCollector(source, session)
    movements = afc.refresh_all()
    total = sum(len(v) for v in movements.values())
    print(f'Futures refresh complete: {total} movements across {len(movements)} sports')
finally:
    session.close()
"
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

SPORTS=("${@:-mlb nrl afl nascar indycar}")

# Map sport key → collector details
declare -A SPORT_MODULES=(
    [mlb]="sports.mlb.collector:MLBCollector"
    [nrl]="sports.nrl.collector:NRLCollector"
    [afl]="sports.afl.collector:AFLCollector"
    [nascar]="sports.nascar.collector:NASCARCollector"
    [indycar]="sports.indycar.collector:IndyCarCollector"
)

echo "=== Sports Collecting Platform — Collection Run ==="
echo "Sports: ${SPORTS[*]}"
echo "Started at $(date -u +'%Y-%m-%dT%H:%M:%SZ')"

for sport in "${SPORTS[@]}"; do
    entry="${SPORT_MODULES[$sport]:-}"
    if [ -z "$entry" ]; then
        echo "WARNING: Unknown sport '$sport' — skipping"
        continue
    fi
    module="${entry%%:*}"
    class_name="${entry##*:}"
    run_collector "$sport" "$module" "$class_name"
done

# Run futures refresh after all collectors
if [ -n "${ODDS_API_KEY:-}" ]; then
    run_futures
else
    echo ""
    echo "Skipping futures refresh (ODDS_API_KEY not set)"
fi

echo ""
echo "=== All collections complete ==="
echo "Finished at $(date -u +'%Y-%m-%dT%H:%M:%SZ')"
