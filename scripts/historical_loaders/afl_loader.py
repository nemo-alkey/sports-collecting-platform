"""scripts/historical_loaders/afl_loader.py — AFL Tables CSV parser."""
import csv, logging, os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)
_DATA_ROOT = Path(os.getenv("SPORTS_DATA_DIR", "data"))


def load_afl(years: List[int]) -> List[Dict[str, Any]]:
    """Return AFL match events from ``data/afl/afl_matches_{year}.csv``."""
    events: List[Dict[str, Any]] = []
    for y in years:
        p = _DATA_ROOT / "afl" / f"afl_matches_{y}.csv"
        if not p.exists():
            logger.warning("AFL data missing: %s", p)
            continue
        with open(p, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                events.append(_row(r, y))
    logger.info("AFL: %d events from %d seasons", len(events), len(years))
    return events


def _row(r: Dict[str, str], year: int) -> Dict[str, Any]:
    h = r.get("Home Team", r.get("home_team", "")).strip()
    a = r.get("Away Team", r.get("away_team", "")).strip()
    return {
        "external_id": f"afl_{h.lower().replace(' ','_')}_{a.lower().replace(' ','_')}_{year}_r{r.get('Round','').strip()}",
        "name": f"{a} @ {h}",
        "start_time": _dt(r.get("Date", "")),
        "status": "finished",
        "venue": r.get("Venue", r.get("venue", "")).strip(),
        "country_code": "AU",
        "round": f"Round {r.get('Round','').strip()}",
        "season": str(year),
        "participants": [
            {"external_id": a.lower().replace(" ", "_"), "name": a, "type": "team", "home": False},
            {"external_id": h.lower().replace(" ", "_"), "name": h, "type": "team", "home": True},
        ],
        "score": {"home": int(r.get("Home Score", 0) or 0), "away": int(r.get("Away Score", 0) or 0)},
    }


def _dt(raw: str) -> str:
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(raw.strip(), f).replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            continue
    return raw.strip()
