"""scripts/historical_loaders/fifa_loader.py — FIFA World Cup Kaggle CSV parser."""
import csv, logging, os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)
_DATA_ROOT = Path(os.getenv("SPORTS_DATA_DIR", "data"))


def load_fifa() -> List[Dict[str, Any]]:
    """Return FIFA match events from ``data/fifa/WorldCupMatches.csv``."""
    p = _DATA_ROOT / "fifa" / "WorldCupMatches.csv"
    if not p.exists():
        logger.warning("FIFA data missing: %s", p)
        return []
    events: List[Dict[str, Any]] = []
    with open(p, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            y = r.get("Year", "")
            if not y:
                continue
            try:
                year = int(float(y))
            except ValueError:
                continue
            events.append(_row(r, year))
    logger.info("FIFA: %d events", len(events))
    return events


def _row(r: Dict[str, str], year: int) -> Dict[str, Any]:
    h = r.get("Home Team Name", "").strip()
    a = r.get("Away Team Name", "").strip()
    return {
        "external_id": f"fifa_{year}_{h.lower().replace(' ','_')}_{a.lower().replace(' ','_')}",
        "name": f"{a} vs {h}",
        "start_time": _dt(r.get("Datetime", r.get("Date", ""))),
        "status": "finished",
        "venue": r.get("Stadium", r.get("City", "")).strip(),
        "country_code": "",
        "round": r.get("Stage", "").strip(),
        "season": str(year),
        "participants": [
            {"external_id": a.lower().replace(" ", "_"), "name": a, "type": "team", "home": False},
            {"external_id": h.lower().replace(" ", "_"), "name": h, "type": "team", "home": True},
        ],
        "score": {"home": int(r.get("Home Team Goals", 0) or 0), "away": int(r.get("Away Team Goals", 0) or 0)},
    }


def _dt(raw: str) -> str:
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(raw.strip(), f).replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            continue
    return raw.strip()
