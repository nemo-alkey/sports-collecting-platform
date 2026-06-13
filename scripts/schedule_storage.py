"""
scripts/schedule_storage.py — Persistent storage for scraped schedules.

Implements Chapter 9 patterns:
- SQLite / PostgreSQL database storage via SQLAlchemy.
- Duplicate detection and upsert (insert-or-update).
- CSV export for offline analysis.
- Integration with the existing core.db_models schema.
"""

from __future__ import annotations

import csv, logging, sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from core.db_models import Event, Participant, Competition, Sport

logger = logging.getLogger(__name__)


class ScheduleStorage:
    """Persist scraped schedule data to DB and CSV.

    Parameters
    ----------
    db_session: SQLAlchemy Session for DB writes.
    """

    def __init__(self, db_session: Optional[Any] = None):
        self.session = db_session

    # ------------------------------------------------------------------
    # DB storage with upsert
    # ------------------------------------------------------------------

    def store_events(
        self, events: List[Dict[str, Any]], sport_code: str, season: str
    ) -> int:
        """Insert or update events in the database.

        Returns the number of new events inserted.
        """
        if self.session is None:
            logger.warning("No DB session — skipping store")
            return 0

        comp_id = self._ensure_competition(sport_code, season)
        inserted = 0

        for ev in events:
            external_id = str(ev.get("external_id", ""))
            if not external_id:
                continue

            existing = (
                self.session.query(Event)
                .filter_by(external_id=external_id)
                .first()
            )

            start_time = ev.get("start_time", "")
            venue = ev.get("venue", "")
            name = ev.get("name", "")
            status = ev.get("status", "scheduled")
            round_name = ev.get("round", "")

            if existing:
                # update if fields differ
                updated = False
                if existing.name != name:
                    existing.name = name; updated = True
                if existing.venue != venue:
                    existing.venue = venue; updated = True
                if existing.status != status:
                    existing.status = status; updated = True
                if updated:
                    logger.debug("Updated event %s", external_id)
            else:
                new_ev = Event(
                    competition_id=comp_id,
                    external_id=external_id,
                    name=name,
                    start_time=start_time,
                    status=status,
                    venue=venue,
                    country_code=ev.get("country_code", ""),
                    round=round_name,
                )
                self.session.add(new_ev)
                self.session.flush()

                # insert participants
                for pdata in ev.get("participants", []):
                    self.session.add(Participant(
                        event_id=new_ev.id,
                        participant_type=pdata.get("type", "team"),
                        name=pdata.get("name", ""),
                        external_id=str(pdata.get("external_id", "")),
                        is_home=pdata.get("home", False),
                    ))

                inserted += 1
                logger.debug("Inserted event %s", external_id)

        self.session.commit()
        logger.info("Stored %d events (%d new) for %s", len(events), inserted, sport_code)
        return inserted

    # ------------------------------------------------------------------
    # CSV export
    # ------------------------------------------------------------------

    @staticmethod
    def export_to_csv(
        events: List[Dict[str, Any]], filename: str, sport_code: str = ""
    ) -> str:
        """Export normalised event dicts to a CSV file.

        Returns the absolute path to the created file.
        """
        path = Path(filename).resolve()
        fieldnames = [
            "sport", "external_id", "start_time", "venue",
            "home_team", "away_team", "round", "status",
        ]

        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()

            for ev in events:
                participants = ev.get("participants", [])
                home = next((p for p in participants if p.get("home")), {})
                away = next((p for p in participants if not p.get("home")), {})
                writer.writerow({
                    "sport": sport_code,
                    "external_id": ev.get("external_id", ""),
                    "start_time": ev.get("start_time", ""),
                    "venue": ev.get("venue", ""),
                    "home_team": home.get("name", ""),
                    "away_team": away.get("name", ""),
                    "round": ev.get("round", ""),
                    "status": ev.get("status", "scheduled"),
                })

        logger.info("Exported %d events to %s", len(events), path)
        return str(path)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _ensure_competition(self, sport_code: str, season: str) -> int:
        """Return (creating if needed) the Competition id for *sport_code*."""
        sport = self.session.query(Sport).filter_by(code=sport_code).first()
        if not sport:
            sport = Sport(name=sport_code.upper(), code=sport_code)
            self.session.add(sport)
            self.session.flush()

        comp_name = f"{sport_code.upper()} {season}"
        comp = (
            self.session.query(Competition)
            .filter_by(sport_id=sport.id, season=season, name=comp_name)
            .first()
        )
        if not comp:
            comp = Competition(
                sport_id=sport.id, name=comp_name, season=season, status="active"
            )
            self.session.add(comp)
            self.session.flush()

        return comp.id
