#!/usr/bin/env python3
"""
scripts/setup_db.py — Create all database tables and seed Sport rows.

Usage::

    python scripts/setup_db.py
    python scripts/setup_db.py --database postgresql://user:pass@localhost/sports
    python scripts/setup_db.py --database sqlite:///sports.db --echo

Creates every table defined in ``core.db_models`` and inserts the six
supported sport rows so that collectors can reference them immediately.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Ensure the project root is on sys.path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from core.db_models import (
    Base,
    Sport,
    Bookmaker,
    SGMCombination,  # ensure table is created
    create_engine,
    init_db,
    sessionmaker,
)

# ---------------------------------------------------------------------------
# Sport seed data
# ---------------------------------------------------------------------------

_SEED_SPORTS = [
    {"name": "Major League Baseball",      "code": "mlb",           "country_code": "US", "is_team_sport": True,  "is_motorsport": False},
    {"name": "National Rugby League",      "code": "nrl",           "country_code": "AU", "is_team_sport": True,  "is_motorsport": False},
    {"name": "Australian Football League", "code": "afl",           "country_code": "AU", "is_team_sport": True,  "is_motorsport": False},
    {"name": "NASCAR Cup Series",          "code": "nascar",        "country_code": "US", "is_team_sport": False, "is_motorsport": True},
    {"name": "NTT IndyCar Series",         "code": "indycar",       "country_code": "US", "is_team_sport": False, "is_motorsport": True},
    {"name": "FIFA World Cup",             "code": "fifa_worldcup", "country_code": "",   "is_team_sport": True,  "is_motorsport": False},
    {"name": "Ultimate Fighting Championship", "code": "ufc",      "country_code": "US", "is_team_sport": False, "is_motorsport": False},
]


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Create all database tables and seed Sport rows.")
    parser.add_argument(
        "--database", "-d",
        default="sqlite:///sports.db",
        help="Database URL (default: sqlite:///sports.db)",
    )
    parser.add_argument(
        "--echo", "-e",
        action="store_true",
        help="Print SQL statements to stdout",
    )
    args = parser.parse_args()

    print(f"Initialising database: {args.database}")
    engine = create_engine(args.database, echo=args.echo)

    # Create all tables
    Base.metadata.create_all(engine)
    print("Tables created.")

    # Seed Sport rows
    SessionLocal = sessionmaker(bind=engine)
    with SessionLocal() as session:
        existing_codes = {s.code for s in session.query(Sport).all()}
        added = 0
        for seed in _SEED_SPORTS:
            if seed["code"] in existing_codes:
                print(f"  Sport '{seed['code']}' already exists — skipping.")
                continue
            session.add(Sport(**seed))
            added += 1
        if added:
            session.commit()
            print(f"Seeded {added} new sport row(s).")
        else:
            print("All sports already seeded.")

        # Seed TAB NZ bookmaker
        tab_nz = session.query(Bookmaker).filter_by(name="TAB NZ").first()
        if tab_nz is None:
            session.add(Bookmaker(
                name="TAB NZ",
                bookmaker_type="SQUARE",
                rate_limit_rps=0.2,
            ))
            session.commit()
            print("  Seeded bookmaker: TAB NZ (SQUARE)")
        else:
            print("  Bookmaker 'TAB NZ' already exists — skipping.")

    print("Database setup complete.")


if __name__ == "__main__":
    main()
