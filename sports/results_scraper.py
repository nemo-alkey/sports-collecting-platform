"""
sports/results_scraper.py — Results, form, and statistics scraper.

Multi-source, multi-sport results ingestion with advanced data cleaning:
- PDF results parsing (Chapter 10).
- HTML table extraction (Chapter 5).
- JSON API integration.
- Text encoding detection and normalisation (Chapter 8).
- Deduplication and merge of partial data.
- Real-time results via WebSocket integration.
- Form data computation (last-N averages, streaks, H2H).
- Statistics aggregation (possession, shots, corners, tackles, etc.).
"""

from __future__ import annotations

import json, logging, re, time
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)

# ---------------------------------------------------------------------------
# Optional dependencies
# ---------------------------------------------------------------------------

try:
    from PyPDF2 import PdfReader as _PdfReader
    _PDF2_AVAILABLE = True
except ImportError:
    _PdfReader = None  # type: ignore
    _PDF2_AVAILABLE = False

try:
    import pdfplumber as _pdfplumber
    _PDFPLUMBER_AVAILABLE = True
except ImportError:
    _pdfplumber = None  # type: ignore
    _PDFPLUMBER_AVAILABLE = False

try:
    from bs4 import BeautifulSoup as _BeautifulSoup
    _BS4_AVAILABLE = True
except ImportError:
    _BeautifulSoup = None  # type: ignore
    _BS4_AVAILABLE = False

try:
    import requests as _requests
except ImportError:
    _requests = None  # type: ignore


# ===================================================================
# Utility: encoding detection & cleaning (Chapter 8)
# ===================================================================

class DataCleaner:
    """Handle encoding issues, whitespace normalisation, and value parsing."""

    _ENCODINGS_TO_TRY = ["utf-8", "latin-1", "cp1252", "iso-8859-1", "utf-16"]

    @classmethod
    def decode_bytes(cls, raw: bytes) -> str:
        """Try multiple encodings until one succeeds without error."""
        for enc in cls._ENCODINGS_TO_TRY:
            try:
                return raw.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        return raw.decode("utf-8", errors="replace")

    @classmethod
    def clean_text(cls, text: str) -> str:
        """Strip extra whitespace, normalise unicode, remove control chars."""
        if not text:
            return ""
        # collapse whitespace
        text = re.sub(r"\s+", " ", text).strip()
        # remove zero-width and control characters
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", text)
        return text

    @classmethod
    def parse_number(cls, raw: str) -> Optional[float]:
        """Try to parse a numeric value from free-form text."""
        if not raw:
            return None
        cleaned = re.sub(r"[^\d.\-]", "", raw.replace(",", ""))
        try:
            return float(cleaned)
        except ValueError:
            return None

    @classmethod
    def parse_percentage(cls, raw: str) -> Optional[float]:
        """Parse "78.3%" → 78.3."""
        if not raw:
            return None
        m = re.search(r"([\d.]+)\s*%", raw)
        return float(m.group(1)) if m else cls.parse_number(raw)


# ===================================================================
# PDF results parser (Chapter 10)
# ===================================================================

class PDFResultsParser:
    """Extract race/match results from PDF documents.

    Many sports authorities distribute results as PDFs.  Uses PyPDF2
    for text extraction and pdfplumber for table extraction when available.
    """

    # ---- race header pattern ----
    _RACE_HEADER = re.compile(
        r"Race\s+(\d+)\s*[-–]\s*(\d{1,2}:\d{2})\s*[-–]\s*(?:\d+[mMfF]\w*)\s*[-–]\s*(.*?)(?=\n)"
    )

    # ---- finishing-order pattern ----
    _RESULT_LINE = re.compile(
        r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z\s\'\-\.]+?)\s{2,}"
        r"([A-Za-z\s\'\-\.]+?)\s{2,}"          # jockey / player
        r"([A-Za-z\s\'\-\.]+?)\s{2,}"          # trainer / team
        r"(\d+/\d+|\d+\.\d+)"                  # odds
    )

    def __init__(self):
        pass

    # ------------------------------------------------------------------
    # text extraction
    # ------------------------------------------------------------------

    def extract_text_from_pdf(self, pdf_path: str) -> str:
        """Extract all text from a PDF (PyPDF2)."""
        if not _PDF2_AVAILABLE:
            raise RuntimeError("PyPDF2 is required for PDF text extraction")
        reader = _PdfReader(pdf_path)  # type: ignore[call-arg]
        parts: List[str] = []
        for page in reader.pages:
            raw = page.extract_text()
            if raw:
                parts.append(raw)
        return "\n".join(parts)

    def extract_tables_from_pdf(self, pdf_path: str) -> List[List[List[str]]]:
        """Extract all tables from a PDF (pdfplumber)."""
        if not _PDFPLUMBER_AVAILABLE:
            raise RuntimeError("pdfplumber is required for PDF table extraction")
        tables: List[List[List[str]]] = []
        with _pdfplumber.open(pdf_path) as pdf:  # type: ignore[attr-defined]
            for page in pdf.pages:
                page_tables = page.extract_tables()
                tables.extend(page_tables)
        return tables

    # ------------------------------------------------------------------
    # parsing
    # ------------------------------------------------------------------

    def parse_race_results(self, pdf_text: str) -> List[Dict[str, Any]]:
        """Parse horse-racing results from PDF plain text."""
        races: List[Dict[str, Any]] = []
        current_race: Optional[Dict[str, Any]] = None

        for line in pdf_text.splitlines():
            line = DataCleaner.clean_text(line)
            if not line:
                continue

            # Race header
            race_match = self._RACE_HEADER.search(line)
            if race_match:
                if current_race:
                    races.append(current_race)
                current_race = {
                    "race_number": int(race_match.group(1)),
                    "time": race_match.group(2),
                    "class": race_match.group(3).strip(),
                    "runners": [],
                }
                continue

            # Runner result line
            if current_race is not None:
                result_match = self._RESULT_LINE.search(line)
                if result_match:
                    current_race["runners"].append({
                        "position": result_match.group(1),
                        "name": DataCleaner.clean_text(result_match.group(2)),
                        "jockey": DataCleaner.clean_text(result_match.group(3)),
                        "trainer": DataCleaner.clean_text(result_match.group(4)),
                        "odds": result_match.group(5),
                    })

        if current_race and current_race.get("runners"):
            races.append(current_race)

        return races

    def parse_sport_results_generic(
        self, pdf_text: str, sport: str
    ) -> List[Dict[str, Any]]:
        """Generic parser — looks for 'Result', 'Final', 'Score' keywords."""
        results: List[Dict[str, Any]] = []
        lines = pdf_text.splitlines()
        for i, line in enumerate(lines):
            clean = DataCleaner.clean_text(line).lower()
            if any(kw in clean for kw in ("final score", "result", "full time", "finish")):
                context = lines[max(0, i - 2): min(len(lines), i + 8)]
                results.append({"line_number": i + 1, "context": " | ".join(context), "sport": sport})
        return results


# ===================================================================
# HTML table scraper (Chapter 5)
# ===================================================================

class HTMLResultsScraper:
    """Extract results and statistics from HTML tables."""

    def __init__(self, rate_limit_s: float = 2.0):
        self.rate_limit_s = rate_limit_s
        self._last_request_at: float = 0.0

    def scrape_table(
        self,
        url: str,
        table_selector: str = "table.results",
        *,
        row_selector: str = "tr",
        cell_selectors: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, str]]:
        """Fetch a page and extract rows from the target table."""
        if _requests is None:
            raise RuntimeError("requests is required for HTML scraping")
        if not _BS4_AVAILABLE:
            raise RuntimeError("beautifulsoup4 is required for HTML scraping")

        # rate limit
        elapsed = time.time() - self._last_request_at
        if elapsed < self.rate_limit_s:
            time.sleep(self.rate_limit_s - elapsed)

        resp = _requests.get(url, timeout=30)
        resp.raise_for_status()
        self._last_request_at = time.time()

        soup = _BeautifulSoup(resp.content, "html.parser")
        table = soup.select_one(table_selector)
        if not table:
            logger.warning("Table %r not found on %s", table_selector, url)
            return []

        rows = table.select(row_selector)
        results: List[Dict[str, str]] = []

        for row in rows:
            if cell_selectors:
                entry: Dict[str, str] = {}
                for field, sel in cell_selectors.items():
                    cell = row.select_one(sel)
                    if cell:
                        entry[field] = DataCleaner.clean_text(cell.get_text())
                if entry:
                    results.append(entry)
            else:
                cells = row.find_all(["td", "th"])
                if len(cells) >= 3:
                    results.append({
                        "col_0": DataCleaner.clean_text(cells[0].get_text()),
                        "col_1": DataCleaner.clean_text(cells[1].get_text()),
                        "col_2": DataCleaner.clean_text(cells[2].get_text()),
                    })

        return results

    def scrape_multiple_pages(
        self, urls: List[str], **kw
    ) -> Dict[str, List[Dict[str, str]]]:
        """Scrape results from multiple URLs."""
        all_results: Dict[str, List[Dict[str, str]]] = {}
        for url in urls:
            try:
                all_results[url] = self.scrape_table(url, **kw)
            except Exception as e:
                logger.error("Failed to scrape %s: %s", url, e)
                all_results[url] = []
        return all_results


# ===================================================================
# JSON API results fetcher
# ===================================================================

class JSONResultsFetcher:
    """Fetch results from JSON-based APIs (Stats API, The Odds API, etc.)."""

    def __init__(self, base_url: str = "", api_key: str = ""):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def fetch(self, path: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict]:
        """GET *path* and return parsed JSON."""
        if _requests is None:
            raise RuntimeError("requests is required")
        url = f"{self.base_url}/{path.lstrip('/')}"
        hdrs = {"Accept": "application/json"}
        if self.api_key:
            params = params or {}
            params["apiKey"] = self.api_key

        try:
            resp = _requests.get(url, params=params, headers=hdrs, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            logger.error("JSON fetch failed for %s: %s", url, e)
            return None

    def fetch_results_for_date(
        self, sport_key: str, date_str: str
    ) -> List[Dict[str, Any]]:
        """Fetch all results for *sport_key* on *date_str* (YYYY-MM-DD)."""
        path = f"sports/{sport_key}/results"
        data = self.fetch(path, {"date": date_str})
        return data if isinstance(data, list) else data.get("results", []) if isinstance(data, dict) else []


# ===================================================================
# Deduplication and merge
# ===================================================================

class ResultMerger:
    """Merge partial result records from multiple sources, deduplicate."""

    @staticmethod
    def normalize(result: Dict[str, Any], sport: str) -> Dict[str, Any]:
        """Ensure a result record has standard top-level keys."""
        out: Dict[str, Any] = {
            "sport": sport,
            "date": result.get("date") or result.get("start_time") or result.get("match_date", ""),
            "home_team": result.get("home_team") or result.get("home", ""),
            "away_team": result.get("away_team") or result.get("away", ""),
            "home_score": DataCleaner.parse_number(str(result.get("home_score", "") or result.get("score_home", ""))),
            "away_score": DataCleaner.parse_number(str(result.get("away_score", "") or result.get("score_away", ""))),
            "venue": result.get("venue", ""),
            "status": result.get("status", "unknown"),
            "source": result.get("source", "unknown"),
            "raw": result,
        }
        return out

    @staticmethod
    def deduplicate_key(result: Dict[str, Any]) -> str:
        """Build a deduplication key from date + teams."""
        date = str(result.get("date", ""))[:10]
        home = DataCleaner.clean_text(str(result.get("home_team", ""))).lower()
        away = DataCleaner.clean_text(str(result.get("away_team", ""))).lower()
        return f"{date}|{home}|{away}"

    @classmethod
    def merge(cls, sources: List[List[Dict[str, Any]]], sport: str) -> List[Dict[str, Any]]:
        """Combine results from multiple sources, keeping the most complete record per key."""
        merged: Dict[str, Dict[str, Any]] = {}
        for batch in sources:
            for raw in batch:
                norm = cls.normalize(raw, sport)
                key = cls.deduplicate_key(norm)
                if key in merged:
                    # merge: fill in missing fields from new record
                    for field in ("home_score", "away_score", "venue", "status"):
                        if merged[key].get(field) is None and norm.get(field) is not None:
                            merged[key][field] = norm[field]
                    merged[key]["raw"] = {**merged[key].get("raw", {}), **norm.get("raw", {})}
                else:
                    merged[key] = norm
        return list(merged.values())


# ===================================================================
# Form data computer
# ===================================================================

class FormComputer:
    """Compute form statistics from series of results."""

    @staticmethod
    def last_n(team_results: List[Dict[str, Any]], n: int = 5) -> Dict[str, Any]:
        """Return W-D-L record and points from the most recent *n* results."""
        wins = draws = losses = gf = ga = 0
        for r in team_results[-n:]:
            home_score = r.get("home_score") or 0
            away_score = r.get("away_score") or 0
            is_home = r.get("home_team", "") == r.get("team")
            scored = home_score if is_home else away_score
            conceded = away_score if is_home else home_score
            if scored > conceded:
                wins += 1
            elif scored == conceded:
                draws += 1
            else:
                losses += 1
            gf += scored
            ga += conceded

        pts = wins * 3 + draws
        return {
            "window": n, "wins": wins, "draws": draws, "losses": losses,
            "points": pts, "goals_for": gf, "goals_against": ga,
            "goal_diff": gf - ga, "form_string": f"{wins}W-{draws}D-{losses}L",
        }

    @staticmethod
    def streak(team_results: List[Dict[str, Any]]) -> Tuple[str, int]:
        """Return current streak direction and length."""
        if not team_results:
            return ("none", 0)
        direction = ""; count = 0
        for r in reversed(team_results):
            home_score = r.get("home_score") or 0
            away_score = r.get("away_score") or 0
            is_home = r.get("home_team", "") == r.get("team")
            scored = home_score if is_home else away_score
            conceded = away_score if is_home else home_score
            if scored > conceded:
                cur = "W"
            elif scored == conceded:
                cur = "D"
            else:
                cur = "L"
            if not direction:
                direction = cur; count = 1
            elif direction == cur:
                count += 1
            else:
                break
        return (direction, count)

    @staticmethod
    def head_to_head(
        team_results: List[Dict[str, Any]], opponent: str
    ) -> Dict[str, Any]:
        """Return H2H record against a specific opponent."""
        wins = draws = losses = 0
        for r in team_results:
            home = r.get("home_team", "")
            away = r.get("away_team", "")
            if opponent not in (home, away):
                continue
            is_home = home == r.get("team")
            scored = r.get("home_score", 0) if is_home else r.get("away_score", 0)
            conceded = r.get("away_score", 0) if is_home else r.get("home_score", 0)
            if scored > conceded:
                wins += 1
            elif scored == conceded:
                draws += 1
            else:
                losses += 1
        return {"opponent": opponent, "wins": wins, "draws": draws, "losses": losses}


# ===================================================================
# Statistics aggregator
# ===================================================================

class StatisticsAggregator:
    """Aggregate per-game statistics: possession, shots, corners, tackles, etc."""

    _STAT_CATEGORIES = [
        "possession", "shots", "shots_on_target", "corners",
        "fouls", "yellow_cards", "red_cards", "tackles",
        "passes", "pass_accuracy", "offsides",
    ]

    @classmethod
    def extract_stats_from_json(
        cls, raw: Dict[str, Any]
    ) -> Dict[str, Dict[str, float]]:
        """Pull team stats from a JSON match-detail payload."""
        stats: Dict[str, Dict[str, float]] = {}
        for side in ("home", "away"):
            team_stats: Dict[str, float] = {}
            for cat in cls._STAT_CATEGORIES:
                if cat in raw:
                    val = raw[cat]
                    if isinstance(val, dict):
                        team_stats[cat] = float(val.get(side, 0) or 0)
                    elif isinstance(val, (int, float)):
                        team_stats[cat] = float(val)
            stats[side] = team_stats
        return stats

    @classmethod
    def season_averages(
        cls, stats_list: List[Dict[str, Dict[str, float]]]
    ) -> Dict[str, Dict[str, float]]:
        """Compute per-team averages from a list of per-match stat dicts."""
        accum: Dict[str, Dict[str, List[float]]] = {
            side: {cat: [] for cat in cls._STAT_CATEGORIES} for side in ("home", "away")
        }
        for match_stats in stats_list:
            for side in ("home", "away"):
                if side in match_stats:
                    for cat in cls._STAT_CATEGORIES:
                        val = match_stats[side].get(cat)
                        if val is not None:
                            accum[side][cat].append(val)
        return {
            side: {
                cat: round(sum(vals) / len(vals), 2) if vals else 0.0
                for cat, vals in side_accum.items()
            }
            for side, side_accum in accum.items()
        }


# ===================================================================
# Real-time results via periodic polling (WebSocket stub)
# ===================================================================

class LiveResultsPoller:
    """Poll a results API until a match finishes."""

    def __init__(self, fetcher: JSONResultsFetcher, poll_interval_s: float = 15.0):
        self.fetcher = fetcher
        self.interval = poll_interval_s

    def wait_for_result(
        self, sport_key: str, event_id: str, timeout_s: float = 3600.0
    ) -> Optional[Dict[str, Any]]:
        """Poll until the event is finished or timeout expires."""
        deadline = time.time() + timeout_s
        path = f"sports/{sport_key}/events/{event_id}"
        while time.time() < deadline:
            data = self.fetcher.fetch(path)
            if data and data.get("status", "").lower() in ("finished", "final", "completed"):
                return data
            time.sleep(self.interval)
        logger.warning("Timeout waiting for result of %s/%s", sport_key, event_id)
        return None
