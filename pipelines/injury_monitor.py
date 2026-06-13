"""
pipelines/injury_monitor.py — Injury & team news monitor.

Scrapes injury reports, team selections, and breaking news from
official league sources, beat writers (Nitter RSS), and Rotowire.
Classifies injury severity via NLP keyword scanning and triggers
CRITICAL alerts when key players are ruled out.

Integrates:
- ``pipelines/notifications.py`` (NotificationService)
- ``pipelines/odds_updater.py`` (IntegrityMonitor)
- ``core/db_models.py`` (new InjuryReport table)
- ``config/injury_sources.yaml``

Concepts: #39 (Integrity/Transparency), #5 (Sharp vs Square news impact)
"""

from __future__ import annotations

import json, logging, re, threading, time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml

from core.utils import utc_now

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Optional dependencies
# ---------------------------------------------------------------------------

try:
    import requests as _requests
except ImportError:
    _requests = None

try:
    from bs4 import BeautifulSoup as _BeautifulSoup
except ImportError:
    _BeautifulSoup = None


# ===================================================================
# Data models
# ===================================================================

class InjuryStatus(str, Enum):
    HEALTHY = "healthy"
    PROBABLE = "probable"
    QUESTIONABLE = "questionable"
    DOUBTFUL = "doubtful"
    OUT = "out"
    LATE_SCRATCH = "late_scratch"
    SUSPENDED = "suspended"
    PERSONAL = "personal"


class NewsType(str, Enum):
    INJURY = "injury"
    TEAM_SELECTION = "team_selection"
    LINEUP = "lineup"
    PITCHER_CHANGE = "pitcher_change"
    BREAKING = "breaking"


class ImpactLevel(str, Enum):
    CRITICAL = "CRITICAL"    # star player ruled out → send alert immediately
    HIGH = "HIGH"            # key starter out / doubtful
    MEDIUM = "MEDIUM"       # rotation player questionable
    LOW = "LOW"             # depth piece


@dataclass
class InjuryReport:
    """One injury / team news item."""
    sport_code: str
    player_name: str
    team: str = ""
    status: InjuryStatus = InjuryStatus.HEALTHY
    news_type: NewsType = NewsType.INJURY
    impact: ImpactLevel = ImpactLevel.LOW
    source_url: str = ""
    summary: str = ""
    detected_at: str = ""
    body_part: str = ""       # optional: knee, hamstring, shoulder, …
    expected_return: str = "" # optional: "2-3 weeks"

    # used for deduplication
    def key(self) -> str:
        return f"{self.sport_code}|{self.player_name}|{self.status.value}|{self.summary[:40]}"


# ===================================================================
# NLP keyword scanner
# ===================================================================

class InjuryClassifier:
    """Classify injury severity and impact from free‑form text."""

    # Patterns → (InjuryStatus, priority)
    _OUT_PATTERNS = [
        (r"\bout\b|\bruled out\b|will not play|won'?t play|to miss|sidelined", InjuryStatus.OUT),
        (r"\blate scratch\b|scratched\s+(?:at|before)\s+(?:warm|tip)", InjuryStatus.LATE_SCRATCH),
        (r"\bsuspended\b|suspension|ban", InjuryStatus.SUSPENDED),
        (r"\bpersonal\s+(?:leave|reasons)\b|bereavement", InjuryStatus.PERSONAL),
        (r"\bdoubtful\b", InjuryStatus.DOUBTFUL),
        (r"\bquestionable\b|game.time decision|game.time call", InjuryStatus.QUESTIONABLE),
        (r"\bprobable\b|expected to play|likely to play", InjuryStatus.PROBABLE),
    ]

    # Body parts for structured extraction
    _BODY_PARTS = [
        "knee", "hamstring", "ankle", "shoulder", "back", "groin",
        "calf", "quad", "hip", "wrist", "elbow", "concussion", "oblique",
        "foot", "rib", "neck", "illness", "covid",
    ]

    @classmethod
    def classify(cls, text: str) -> Tuple[InjuryStatus, str]:
        """Return (status, body_part) for a block of text."""
        text_lower = text.lower()
        for pattern, status in cls._OUT_PATTERNS:
            if re.search(pattern, text_lower):
                body = cls._extract_body_part(text_lower)
                return status, body
        return InjuryStatus.HEALTHY, ""

    @classmethod
    def _extract_body_part(cls, text: str) -> str:
        for part in cls._BODY_PARTS:
            if part in text:
                return part
        return ""

    @classmethod
    def assess_impact(
        cls, player_name: str, status: InjuryStatus, star_players: Set[str]
    ) -> ImpactLevel:
        """Determine impact level based on player importance."""
        is_star = any(star.lower() in player_name.lower() for star in star_players)
        if status in (InjuryStatus.OUT, InjuryStatus.LATE_SCRATCH, InjuryStatus.SUSPENDED):
            return ImpactLevel.CRITICAL if is_star else ImpactLevel.HIGH
        if status in (InjuryStatus.DOUBTFUL, InjuryStatus.QUESTIONABLE):
            return ImpactLevel.HIGH if is_star else ImpactLevel.MEDIUM
        return ImpactLevel.LOW


# ===================================================================
# Source configuration
# ===================================================================

class InjurySourceConfig:
    """Load source URLs and star‑player lists from config YAML."""

    def __init__(self, config_path: Optional[str] = None):
        if config_path is None:
            config_path = str(Path(__file__).resolve().parent.parent / "config" / "injury_sources.yaml")
        self._data = self._load(config_path)

    @staticmethod
    def _load(path: str) -> Dict[str, Any]:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return yaml.safe_load(fh) or {}
        except FileNotFoundError:
            logger.warning("Injury source config not found: %s", path)
            return {}

    def get_sources(self, sport_code: str) -> List[Dict[str, str]]:
        """Return list of ``{url, type}`` for *sport_code*."""
        sport_cfg = self._data.get(sport_code, {})
        return sport_cfg.get("sources", [])

    def get_star_players(self, sport_code: str) -> Set[str]:
        """Return set of star‑player name fragments for impact assessment."""
        sport_cfg = self._data.get(sport_code, {})
        return {s.lower() for s in sport_cfg.get("star_players", [])}

    def get_team_news_urls(self, sport_code: str) -> List[str]:
        """URLs for team‑selection / lineup pages."""
        sport_cfg = self._data.get(sport_code, {})
        return sport_cfg.get("team_news_urls", [])


# ===================================================================
# Injury monitor — main class
# ===================================================================

class InjuryMonitor:
    """Scrape injury reports, team news, and breaking news per sport.

    Parameters
    ----------
    session: SQLAlchemy Session (for DB writes).
    notification: optional ``NotificationService``.
    config_path: path to ``injury_sources.yaml``.
    poll_interval_minutes: how often to scan (default 15).
    """

    def __init__(
        self,
        session: Any = None,
        notification: Any = None,
        config_path: Optional[str] = None,
        poll_interval_minutes: float = 15.0,
    ):
        self.session = session
        self.notification = notification
        self._config = InjurySourceConfig(config_path)
        self._interval = poll_interval_minutes * 60.0
        self._seen_keys: Set[str] = set()  # dedup
        self._classifier = InjuryClassifier()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._reports: List[InjuryReport] = []

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start(self):
        if self._thread is not None:
            return
        logger.info("InjuryMonitor starting (interval=%.0f min)", self._interval / 60.0)
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5.0)

    def _poll_loop(self):
        while not self._stop.is_set():
            try:
                self.poll_all_sports()
            except Exception:
                logger.exception("InjuryMonitor poll error")
            self._stop.wait(timeout=self._interval)

    # ------------------------------------------------------------------
    # polling
    # ------------------------------------------------------------------

    def poll_all_sports(self):
        for sport_code in ("mlb", "nrl", "afl", "fifa", "nascar", "indycar"):
            try:
                self.poll_sport(sport_code)
            except Exception:
                logger.exception("Injury poll failed for %s", sport_code)

    def poll_sport(self, sport_code: str):
        sources = self._config.get_sources(sport_code)
        stars = self._config.get_star_players(sport_code)
        team_urls = self._config.get_team_news_urls(sport_code)

        # scrape injury sources
        for src in sources:
            injuries = self._scrape_source(sport_code, src["url"], src.get("type", "html"), stars)
            for report in injuries:
                self._process_report(report)

        # scrape team news / lineups
        for url in team_urls:
            reports = self._scrape_team_news(sport_code, url, stars)
            for report in reports:
                self._process_report(report)

    # ------------------------------------------------------------------
    # scraping
    # ------------------------------------------------------------------

    def _scrape_source(
        self, sport_code: str, url: str, src_type: str, stars: Set[str]
    ) -> List[InjuryReport]:
        if _requests is None:
            return []

        if src_type == "html" and _BeautifulSoup is not None:
            return self._scrape_html(sport_code, url, stars)
        if src_type == "rss":
            return self._scrape_rss(sport_code, url, stars)
        return []

    def _scrape_html(
        self, sport_code: str, url: str, stars: Set[str]
    ) -> List[InjuryReport]:
        reports: List[InjuryReport] = []
        try:
            resp = _requests.get(url, timeout=15)
            soup = _BeautifulSoup(resp.content, "html.parser")
        except Exception:
            logger.debug("HTML fetch failed for %s", url)
            return reports

        # Common injury‑table selectors
        rows = soup.select("table.injury tr, table.injuries tr, .injury-report tr, .player-injury")
        for row in rows:
            text = row.get_text(" ", strip=True)
            if not text:
                continue
            status, body_part = self._classifier.classify(text)
            if status == InjuryStatus.HEALTHY:
                continue

            # extract player name (first link or bold text)
            name_el = row.find("a") or row.find("strong") or row.find("b")
            player_name = str(name_el.get_text(strip=True)) if name_el else ""
            if not player_name or player_name.startswith("<"):
                words = text.split()
                player_name = " ".join(words[:2]) if len(words) >= 2 else (words[0] if words else "")
            team_el = row.select_one(".team, .team-name")
            team = str(team_el.get_text(strip=True)) if team_el else ""
            if not team or team.startswith("<"):
                team = ""

            impact = self._classifier.assess_impact(player_name, status, stars)
            reports.append(InjuryReport(
                sport_code=sport_code, player_name=player_name, team=team,
                status=status, impact=impact, source_url=url, summary=text[:200],
                body_part=body_part, detected_at=utc_now().isoformat(),
            ))
        return reports

    def _scrape_rss(
        self, sport_code: str, url: str, stars: Set[str]
    ) -> List[InjuryReport]:
        reports: List[InjuryReport] = []
        try:
            resp = _requests.get(url, timeout=15)
            soup = _BeautifulSoup(resp.content, "xml") if _BeautifulSoup else None
        except Exception:
            return reports

        if soup is None:
            return reports

        items = soup.find_all("item") or soup.find_all("entry")
        for item in items:
            title_el = item.find("title")
            desc_el = item.find("description") or item.find("summary")
            title = title_el.get_text(strip=True) if title_el else ""
            desc = desc_el.get_text(strip=True) if desc_el else ""
            full_text = f"{title} {desc}".lower()

            status, body_part = self._classifier.classify(full_text)
            if status == InjuryStatus.HEALTHY:
                continue

            # guess player name from title
            player_name = title.split(" - ")[0].split(":")[0].strip()
            impact = self._classifier.assess_impact(player_name, status, stars)

            reports.append(InjuryReport(
                sport_code=sport_code, player_name=player_name,
                status=status, impact=impact, source_url=url,
                summary=title[:200], body_part=body_part,
                detected_at=utc_now().isoformat(),
                news_type=NewsType.BREAKING,
            ))
        return reports

    def _scrape_team_news(
        self, sport_code: str, url: str, stars: Set[str]
    ) -> List[InjuryReport]:
        """Scrape team‑selection / lineup pages for TBD players ruled out."""
        reports: List[InjuryReport] = []
        try:
            resp = _requests.get(url, timeout=15)
            soup = _BeautifulSoup(resp.content, "html.parser")
        except Exception:
            return reports

        # Look for "OUT", "IN", "doubtful" in team lists
        rows = soup.select("table.team-list tr, .team-news-item")
        for row in rows:
            text = row.get_text(" ", strip=True)
            status, body = self._classifier.classify(text)
            if status == InjuryStatus.HEALTHY:
                continue
            name_el = row.find("a") or row.find("strong")
            player_name = name_el.get_text(strip=True) if name_el else ""
            impact = self._classifier.assess_impact(player_name, status, stars)
            reports.append(InjuryReport(
                sport_code=sport_code, player_name=player_name,
                status=status, impact=impact, source_url=url, summary=text[:200],
                news_type=NewsType.TEAM_SELECTION if "team" in text.lower() else NewsType.LINEUP,
                body_part=body, detected_at=utc_now().isoformat(),
            ))
        return reports

    # ------------------------------------------------------------------
    # report processing
    # ------------------------------------------------------------------

    def _process_report(self, report: InjuryReport):
        """Deduplicate, alert, store, and adjust power ratings."""
        key = report.key()
        if key in self._seen_keys:
            return
        self._seen_keys.add(key)
        self._reports.append(report)

        # log
        logger.info(
            "INJURY: %s %s %s — %s (impact=%s)",
            report.sport_code.upper(), report.player_name, report.status.value,
            report.body_part or "?",
            report.impact.value,
        )

        # alert on CRITICAL / HIGH
        if report.impact in (ImpactLevel.CRITICAL, ImpactLevel.HIGH):
            self._send_alert(report)

        # store to DB
        self._store_report(report)

    def _send_alert(self, report: InjuryReport):
        if self.notification is None:
            return
        try:
            self.notification.send(
                alert_type="INJURY_ALERT",
                severity=report.impact.value,
                title=f"Injury: {report.player_name} — {report.status.value.upper()}",
                message=f"{report.sport_code.upper()} | {report.player_name} ({report.team}) is {report.status.value}. {report.body_part or ''} {report.summary[:100]}",
                data={
                    "sport_code": report.sport_code,
                    "player_name": report.player_name,
                    "status": report.status.value,
                    "impact": report.impact.value,
                },
            )
        except Exception:
            logger.exception("Failed to send injury alert for %s", report.player_name)

    def _store_report(self, report: InjuryReport):
        if self.session is None:
            return
        try:
            from core.db_models import InjuryReport as InjuryOrm
            orm = InjuryOrm(
                sport_code=report.sport_code,
                player_name=report.player_name,
                team=report.team,
                status=report.status.value,
                impact=report.impact.value,
                source_url=report.source_url,
                summary=report.summary,
                body_part=report.body_part,
                detected_at=utc_now(),
            )
            self.session.add(orm)
            self.session.commit()
        except Exception:
            logger.exception("Failed to store injury report for %s", report.player_name)

    # ------------------------------------------------------------------
    # query
    # ------------------------------------------------------------------

    def get_reports(self, sport_code: Optional[str] = None, impact: Optional[ImpactLevel] = None) -> List[InjuryReport]:
        reports = self._reports
        if sport_code:
            reports = [r for r in reports if r.sport_code == sport_code]
        if impact:
            reports = [r for r in reports if r.impact == impact]
        return reports

    def get_currently_out(self, sport_code: Optional[str] = None) -> List[InjuryReport]:
        return [r for r in self.get_reports(sport_code) if r.status in (InjuryStatus.OUT, InjuryStatus.LATE_SCRATCH)]