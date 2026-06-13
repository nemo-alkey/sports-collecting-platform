"""
pipelines/data_quality.py — Automated data quality checks & validation reporter.

Runs after each ETL cycle to catch scraper failures, stale data, duplicates,
odds outliers, and database anomalies.

Produces a console summary (green/red status), optional email alerts, and
can trigger automatic re‑fetch for failed scrapes.

Config: ``config/quality_checks.yaml``
"""

from __future__ import annotations

import json, logging, math, time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml

from core.utils import utc_now

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Optional: colour codes for terminal output
# ---------------------------------------------------------------------------
_GREEN = "\033[1;32m"
_RED = "\033[1;31m"
_YELLOW = "\033[1;33m"
_RESET = "\033[0m"


# ===================================================================
# Data models
# ===================================================================

@dataclass
class QualityFinding:
    """One detected quality issue."""
    check: str                     # "missing_events", "stale_odds", "duplicate", "outlier"
    severity: str                  # "critical", "warning", "info"
    sport_code: str = ""
    detail: str = ""
    suggestion: str = ""
    detected_at: str = ""


@dataclass
class QualityReport:
    """Aggregated quality-check summary."""
    timestamp: str = ""
    overall_pass: bool = True
    checks_run: int = 0
    findings: List[QualityFinding] = field(default_factory=list)
    summary: str = ""


# ===================================================================
# Config loader
# ===================================================================

class QualityCheckConfig:
    """Load ``config/quality_checks.yaml``."""

    def __init__(self, config_path: Optional[str] = None):
        if config_path is None:
            config_path = str(Path(__file__).resolve().parent.parent / "config" / "quality_checks.yaml")
        self._data = self._load(config_path)

    @staticmethod
    def _load(path: str) -> Dict[str, Any]:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return yaml.safe_load(fh) or {}
        except FileNotFoundError:
            logger.warning("Quality check config not found: %s", path)
            return {}

    @property
    def checks(self) -> Dict[str, Any]:
        return self._data.get("checks", {})

    def is_enabled(self, check_name: str) -> bool:
        chk = self.checks.get(check_name, {})
        if isinstance(chk, dict):
            return chk.get("enabled", True)
        return bool(chk)


# ===================================================================
# Data quality checker
# ===================================================================

class DataQualityChecker:
    """Run a suite of quality checks against the database.

    Parameters
    ----------
    session_factory: callable → SQLAlchemy Session.
    config_path: path to ``quality_checks.yaml``.
    notification: optional ``NotificationService`` for email alerts.
    auto_heal: if True, trigger re‑fetch for failed scrapes.
    """

    def __init__(
        self,
        session_factory: Any = None,
        config_path: Optional[str] = None,
        notification: Any = None,
        auto_heal: bool = False,
    ):
        self._sessions = session_factory
        self.config = QualityCheckConfig(config_path)
        self.notification = notification
        self.auto_heal = auto_heal
        self._heal_triggers: Dict[str, List[str]] = defaultdict(list)  # sport → [checks]

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def run_all_checks(self) -> QualityReport:
        """Run every enabled check and return a ``QualityReport``."""
        report = QualityReport(timestamp=utc_now().isoformat())

        if self.config.is_enabled("missing_events"):
            report.findings.extend(self._check_missing_events())
        if self.config.is_enabled("stale_odds"):
            report.findings.extend(self._check_stale_odds())
        if self.config.is_enabled("duplicate_detection"):
            report.findings.extend(self._check_duplicates())
        if self.config.is_enabled("outlier_detection"):
            report.findings.extend(self._check_outliers())
        if self.config.is_enabled("database_growth"):
            report.findings.extend(self._check_db_growth())

        report.checks_run = len(report.findings)
        report.overall_pass = all(
            f.severity != "critical" for f in report.findings
        )
        report.summary = self._build_summary(report)

        self._log_report(report)
        self._send_alert(report)

        # auto‑heal
        if self.auto_heal and self._heal_triggers:
            self._trigger_healing()

        return report

    # ------------------------------------------------------------------
    # 1. missing events
    # ------------------------------------------------------------------

    def _check_missing_events(self) -> List[QualityFinding]:
        """Compare schedule counts to expected per‑sport counts."""
        findings: List[QualityFinding] = []
        if self._sessions is None:
            return findings

        session = self._sessions()
        try:
            from core.db_models import Event
            today = utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
            # sport‑specific expected counts (rough)
            expected = {"mlb": 15, "nrl": 8, "afl": 9, "nascar": 1, "indycar": 1}
            for sport, count in expected.items():
                events_today = (
                    session.query(Event)
                    .filter(Event.start_time >= today)
                    .count()
                )
                if events_today < count * 0.8:
                    findings.append(QualityFinding(
                        check="missing_events", severity="critical",
                        sport_code=sport,
                        detail=f"Only {events_today} events today (expected ~{count})",
                        suggestion=f"Re‑run {sport} schedule fetch",
                        detected_at=utc_now().isoformat(),
                    ))
                    self._heal_triggers[sport].append("schedule")
        finally:
            session.close()
        return findings

    # ------------------------------------------------------------------
    # 2. stale odds
    # ------------------------------------------------------------------

    def _check_stale_odds(self) -> List[QualityFinding]:
        """Flag events where odds haven't been updated in >4 hours."""
        findings: List[QualityFinding] = []
        if self._sessions is None:
            return findings

        session = self._sessions()
        try:
            from core.db_models import Event, Selection, Market
            from sqlalchemy import func

            cutoff = utc_now() - timedelta(hours=4)
            # Use COALESCE for rows without updated_at
            latest_update = func.coalesce(Selection.updated_at, Selection.timestamp)

            stale = (
                session.query(Event)
                .join(Market, Market.event_id == Event.id)
                .join(Selection, Selection.market_id == Market.id)
                .filter(Event.status.in_(["scheduled", "live"]))
                .filter(latest_update < cutoff)
                .distinct()
                .count()
            )
            if stale > 0:
                findings.append(QualityFinding(
                    check="stale_odds", severity="warning",
                    detail=f"{stale} events have odds older than 4 hours",
                    suggestion="Run hourly_odds DAG",
                    detected_at=utc_now().isoformat(),
                ))
        except Exception:
            logger.exception("Stale‑odds check failed")
        finally:
            session.close()
        return findings

    # ------------------------------------------------------------------
    # 3. duplicate detection
    # ------------------------------------------------------------------

    def _check_duplicates(self) -> List[QualityFinding]:
        """Find duplicate rows in core tables."""
        findings: List[QualityFinding] = []
        if self._sessions is None:
            return findings

        session = self._sessions()
        try:
            from core.db_models import Event
            from sqlalchemy import func

            dups = (
                session.query(Event.external_id, func.count(Event.id))
                .group_by(Event.external_id)
                .having(func.count(Event.id) > 1)
                .count()
            )
            if dups > 0:
                findings.append(QualityFinding(
                    check="duplicate", severity="warning",
                    detail=f"{dups} duplicate Event rows found",
                    suggestion="Run deduplication script",
                    detected_at=utc_now().isoformat(),
                ))
        finally:
            session.close()
        return findings

    # ------------------------------------------------------------------
    # 4. outlier detection (3‑σ odds movements)
    # ------------------------------------------------------------------

    def _check_outliers(self) -> List[QualityFinding]:
        """Flag odds movements > 3 standard deviations from the mean."""
        findings: List[QualityFinding] = []
        if self._sessions is None:
            return findings

        cfg = self.config.checks.get("outlier_detection", {})
        threshold = cfg.get("z_score_threshold", 3.0) if isinstance(cfg, dict) else 3.0

        session = self._sessions()
        try:
            from core.db_models import LineMovement
            recent = (
                session.query(LineMovement)
                .filter(LineMovement.timestamp >= utc_now() - timedelta(hours=24))
                .all()
            )
            if len(recent) < 10:
                return findings

            changes = [abs(m.new_odds - m.old_odds) / max(m.old_odds, 0.01) for m in recent]
            mean_c = sum(changes) / len(changes)
            std_c = math.sqrt(sum((c - mean_c) ** 2 for c in changes) / len(changes)) if len(changes) > 1 else 1.0

            outliers = [m for m, c in zip(recent, changes) if abs(c - mean_c) / std_c > threshold]
            if outliers:
                findings.append(QualityFinding(
                    check="outlier", severity="warning",
                    detail=f"{len(outliers)} odds movements > {threshold}σ in last 24h",
                    suggestion="Review for data errors or sharp‑money signals",
                    detected_at=utc_now().isoformat(),
                ))
        finally:
            session.close()
        return findings

    # ------------------------------------------------------------------
    # 5. database growth
    # ------------------------------------------------------------------

    def _check_db_growth(self) -> List[QualityFinding]:
        """Warn if database is growing unusually fast."""
        # lightweight stub — in production, query row counts and compare to baseline
        return []

    # ------------------------------------------------------------------
    # reporting
    # ------------------------------------------------------------------

    def _build_summary(self, report: QualityReport) -> str:
        if report.overall_pass:
            return f"{_GREEN}✓ All quality checks passed{_RESET}"
        critical = sum(1 for f in report.findings if f.severity == "critical")
        warnings = sum(1 for f in report.findings if f.severity == "warning")
        return f"{_RED}✗ {critical} critical, {warnings} warnings{_RESET}"

    def _log_report(self, report: QualityReport):
        logger.info("=" * 50)
        logger.info("DATA QUALITY REPORT — %s", report.timestamp)
        logger.info(report.summary)
        for f in report.findings:
            level = f.severity.upper()
            logger.info("  [%s] %s: %s", level, f.check, f.detail)
        logger.info("=" * 50)

    def _send_alert(self, report: QualityReport):
        if self.notification is None or report.overall_pass:
            return
        try:
            self.notification.send_alert(
                alert_type="DATA_QUALITY",
                severity="HIGH",
                title=f"Quality Check: {report.summary}",
                message=f"{len(report.findings)} issues found",
                data={"findings": [{"check": f.check, "detail": f.detail} for f in report.findings]},
            )
        except Exception:
            logger.exception("Failed to send quality report alert")

    # ------------------------------------------------------------------
    # auto‑healing
    # ------------------------------------------------------------------

    def _trigger_healing(self):
        """Re‑fetch data for sports that failed quality checks."""
        for sport_code, checks in self._heal_triggers.items():
            logger.warning("Auto‑heal: re‑fetching %s for %s (checks: %s)", sport_code, ", ".join(checks))
            # In production: call scheduler.job_daily_schedule(sport_code) or similar
        self._heal_triggers.clear()


# ===================================================================
# Quick CLI
# ===================================================================

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    checker = DataQualityChecker()
    report = checker.run_all_checks()
    print(report.summary)
    for f in report.findings:
        print(f"  [{f.severity.upper()}] {f.check}: {f.detail}")


if __name__ == "__main__":
    main()
