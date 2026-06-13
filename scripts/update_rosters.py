#!/usr/bin/env python3
"""
scripts/update_rosters.py — Force a roster refresh for a competition.

Usage:
    python scripts/update_rosters.py --competition fifa_worldcup --season 2026
    python scripts/update_rosters.py --competition fifa_worldcup --season 2026 --team ARG

Walks:
    1. Resolve Competition id from Sport + season.
    2. Instantiate ``FIFARosterScraper`` with a DB session.
    3. Call ``store_roster(comp_id, fifa_code)`` per team.
    4. Print summary.

Requires: ``SPORTS_DATABASE_URL`` env var (defaults to ``sqlite:///sports.db``).
"""

from __future__ import annotations

import logging, os, sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from core.db_models import Competition, Sport, create_session_factory
from sports.fifa_worldcup.roster_scraper import FIFARosterScraper

logger = logging.getLogger(__name__)


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    import argparse

    p = argparse.ArgumentParser(description="Roster refresh CLI")
    p.add_argument("--competition", default="fifa_worldcup", help="sport code")
    p.add_argument("--season", default="2026", help="competition season")
    p.add_argument("--team", default=None, help="single FIFA code (e.g. ARG)")
    p.add_argument("--database-url", default=None, help="DB connection URL")
    args = p.parse_args()

    db_url = args.database_url or os.getenv("SPORTS_DATABASE_URL", "sqlite:///sports.db")
    SessionLocal = create_session_factory(db_url)
    session = SessionLocal()

    try:
        # Resolve competition
        sport = session.query(Sport).filter_by(code=args.competition).first()
        if sport is None:
            print(f"Sport '{args.competition}' not found in DB. Run setup_db.py first.")
            sys.exit(1)

        comp = (
            session.query(Competition)
            .filter_by(sport_id=sport.id, season=args.season)
            .first()
        )
        if comp is None:
            print(f"Competition '{args.competition}' season '{args.season}' not found.")
            sys.exit(1)

        scraper = FIFARosterScraper(session=session)
        if args.team:
            count = scraper.store_roster(comp.id, args.team)
            print(f"Stored {count} players for {args.team}")
        else:
            count = scraper.store_all_rosters(comp.id)
            print(f"Stored {count} total players across all teams")

    finally:
        session.close()


if __name__ == "__main__":
    main()
