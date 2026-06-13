"""scripts/historical_loaders/motorsport_loader.py — Racing Reference CSV parser."""
import csv, logging, os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)
_DATA_ROOT = Path(os.getenv("SPORTS_DATA_DIR", "data"))


def load_motorsport(sport: str, years: List[int]) -> List[Dict[str, Any]]:
    """Return race events for *sport* ('nascar' or 'indycar')."""
    events: List[Dict[str, Any]] = []
    for y in years:
        p = _DATA_ROOT / sport / f"races_{y}.csv"
        if not p.exists():
            logger.warning("%s data missing: %s", sport, p)
            continue
        with open(p, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                events.append(_row(r, sport, y))
    logger.info("%s: %d events from %d seasons", sport, len(events), len(years))
    return events


def _row(r: Dict[str, str], sport: str, year: int) -> Dict[str, Any]:
    track = r.get("Track", r.get("track", "")).strip()
    return {
        "external_id": f"{sport}_{year}_{track.lower().replace(' ','_').replace('/','_')}",
        "name": r.get("Race", r.get("race_name", track)).strip(),
        "start_time": _dt(r.get("Date", "")),
        "status": "finished",
        "venue": track,
        "country_code": "US",
        "round": f"Race {(r.get('Round','') or r.get('race_number','')).strip()}",
        "season": str(year),
        "scheduled_laps": int(r.get("Laps", r.get("laps", 0)) or 0),
        "track_type": r.get("track_type", r.get("Track Type", "")).strip(),
        "participants": [],
        "result": {"winner": r.get("Winner", "").strip(), "pole": r.get("Pole", "").strip()},
    }


def _dt(raw: str) -> str:
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(raw.strip(), f).replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            continue
    return raw.strip()
