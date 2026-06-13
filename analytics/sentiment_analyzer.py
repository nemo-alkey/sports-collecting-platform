"""
analytics/sentiment_analyzer.py — Public betting sentiment analysis & fade signals.

Consumes ``SentimentPoint`` data from ``pipelines/sentiment_scraper.py``
and generates contrarian fade alerts when public betting is overwhelmingly
on one side.

Concepts: #2 (Bet Numbers, Not Drivers), #22 (Public Betting Bias)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)


# ===================================================================
# Data models
# ===================================================================

@dataclass
class FadeSignal:
    """A contrarian alert."""
    event_id: str
    selection: str
    public_bet_pct: float
    fade_direction: str       # "FADE_HOME" | "FADE_AWAY" | "FADE_OVER" | "FADE_UNDER"
    confidence: float         # 0–1
    reason: str = ""
    detected_at: str = ""


@dataclass
class SentimentTrend:
    """Tracking how sentiment evolves over time for one selection."""
    event_id: str
    selection: str
    points: List[float] = field(default_factory=list)  # chronological sentiment scores
    first_seen: str = ""
    last_updated: str = ""

    def slope(self) -> float:
        """Simple linear trend — positive = growing public love (fade candidate)."""
        if len(self.points) < 3:
            return 0.0
        n = len(self.points)
        x = list(range(n))
        mean_x = sum(x) / n
        mean_y = sum(self.points) / n
        numer = sum((xi - mean_x) * (yi - mean_y) for xi, yi in zip(x, self.points))
        denom = sum((xi - mean_x) ** 2 for xi in x)
        return numer / denom if denom > 0 else 0.0


# ===================================================================
# Sentiment analyzer
# ===================================================================

class SentimentAnalyzer:
    """Analyze public betting data and generate fade signals.

    Parameters
    ----------
    fade_threshold: public_bet_pct above which a fade signal is generated (default 65).
    handle_divergence_threshold: minimum % gap between bet % and handle % (default 10).
    trend_confidence: weight given to trend vs. snapshot (default 0.4).
    """

    def __init__(
        self,
        *,
        fade_threshold: float = 65.0,
        handle_divergence_threshold: float = 10.0,
        trend_confidence: float = 0.4,
    ):
        self.fade_threshold = fade_threshold
        self.handle_divergence_threshold = handle_divergence_threshold
        self.trend_confidence = trend_confidence
        self._trends: Dict[Tuple[str, str], SentimentTrend] = {}

    # ------------------------------------------------------------------
    # fade signal detection
    # ------------------------------------------------------------------

    def detect_fade(
        self,
        event_id: str,
        selection: str,
        public_bet_pct: float,
        handle_pct: Optional[float] = None,
        power_rating_edge: Optional[float] = None,
    ) -> Optional[FadeSignal]:
        """Check whether the public is too heavy on *selection* and generate a fade alert.

        Parameters
        ----------
        event_id: unique event identifier.
        selection: the side being bet (home/away/over/under).
        public_bet_pct: % of bets on this selection (0–100).
        handle_pct: % of money on this selection (optional). If diverging from
            bet % by >10 points, sharp money may be on the other side.
        power_rating_edge: edge according to the model (positive = this
            selection is value). If model agrees with public, reduce confidence.

        Returns
        -------
        ``FadeSignal`` if a fade is warranted, otherwise ``None``.
        """
        if public_bet_pct < self.fade_threshold:
            return None

        # base confidence: how far over the threshold
        confidence = (public_bet_pct - self.fade_threshold) / (100.0 - self.fade_threshold)

        reason = f"Public betting {public_bet_pct:.0f}% on {selection}"

        # handle divergence: if money % is significantly lower than bet %, sharps may disagree
        if handle_pct is not None and (public_bet_pct - handle_pct) > self.handle_divergence_threshold:
            confidence += 0.15
            reason += f", handle only {handle_pct:.0f}% (sharp divergence)"

        # power rating disagreement: if the model says the public side is wrong, boost confidence
        if power_rating_edge is not None and power_rating_edge < 0:
            confidence += 0.20
            reason += ", model disagrees with public"

        # trend overlay
        trend_confidence = self._trend_boost(event_id, selection)
        confidence = confidence * (1 - self.trend_confidence) + trend_confidence * self.trend_confidence

        confidence = min(1.0, max(0.0, confidence))

        # determine fade direction
        direction = self._fade_direction(event_id, selection)

        if confidence >= 0.3:
            return FadeSignal(
                event_id=event_id, selection=selection,
                public_bet_pct=public_bet_pct, fade_direction=direction,
                confidence=round(confidence, 3), reason=reason,
                detected_at=_utc_now().isoformat(),
            )
        return None

    def _fade_direction(self, event_id: str, selection: str) -> str:
        """Map selection to a standard fade direction code."""
        sel_lower = selection.lower()
        if "home" in sel_lower:
            return "FADE_HOME"
        if "away" in sel_lower:
            return "FADE_AWAY"
        if "over" in sel_lower:
            return "FADE_OVER"
        if "under" in sel_lower:
            return "FADE_UNDER"
        return "FADE_FAVORITE"

    # ------------------------------------------------------------------
    # trend tracking
    # ------------------------------------------------------------------

    def record_sentiment(self, event_id: str, selection: str, score: float):
        """Feed a sentiment data point into the trend tracker."""
        key = (event_id, selection)
        if key not in self._trends:
            now = _utc_now().isoformat()
            self._trends[key] = SentimentTrend(event_id=event_id, selection=selection, first_seen=now)
        self._trends[key].points.append(score)
        self._trends[key].last_updated = _utc_now().isoformat()

    def _trend_boost(self, event_id: str, selection: str) -> float:
        """Return confidence boost based on sentiment trend slope."""
        key = (event_id, selection)
        trend = self._trends.get(key)
        if trend is None or len(trend.points) < 3:
            return 0.0
        slope = trend.slope()
        # positive slope = growing public love → stronger fade signal
        return min(1.0, max(0.0, slope * 5.0 + 0.2))

    def get_trend(self, event_id: str, selection: str) -> Optional[SentimentTrend]:
        return self._trends.get((event_id, selection))

    # ------------------------------------------------------------------
    # batch analysis
    # ------------------------------------------------------------------

    def analyze_batch(
        self, points: List[Any]
    ) -> List[FadeSignal]:
        """Run fade detection on a batch of ``SentimentPoint`` or similar objects.

        Each point must have: ``event_id``, ``selection``, ``public_bet_pct``,
        and optionally ``handle_pct``.
        """
        signals: List[FadeSignal] = []
        for pt in points:
            signal = self.detect_fade(
                event_id=getattr(pt, "event_id", ""),
                selection=getattr(pt, "selection", ""),
                public_bet_pct=getattr(pt, "public_bet_pct", 50.0),
                handle_pct=getattr(pt, "handle_pct", None),
            )
            if signal:
                signals.append(signal)
                logger.info(
                    "FADE SIGNAL: %s %s (%.0f%%) confidence=%.2f",
                    signal.event_id, signal.fade_direction,
                    signal.public_bet_pct, signal.confidence,
                )
        return signals
