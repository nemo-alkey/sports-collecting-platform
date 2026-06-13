"""
analytics/dashboard.py — Professional betting console (Van Smith's Digital Notebook).

Integrates Concepts:
  #4  — Overround calculation
  #5  — Sharp vs Square bookmakers
  #10 — Law of Large Numbers
  #11 — Standard Deviation
  #12 — Statistical Significance (p-values)
  #14 — Kelly Criterion
  #15 — Arbitrage / Middling
  #20 — Power Ratings
  #24 — Key Numbers
  #29 — Regression to Mean
  #30 — Favorite-Longshot Bias
  #31-34 — Bankroll Management & Record Keeping
  #38 — Hedging / PropSwap
"""

from __future__ import annotations

import json, logging, math, time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)

# ===================================================================
# Enums
# ===================================================================

class SignificanceLevel(str, Enum):
    GREEN = "green"     # p < 0.05 — statistically significant skill
    YELLOW = "yellow"   # 0.05 ≤ p < 0.20 — promising but inconclusive
    RED = "red"         # p ≥ 0.20 — likely random

class AlertType(str, Enum):
    STEAM_MOVE = "steam_move"; RLM = "reverse_line_movement"
    KEY_NUMBER_CROSS = "key_number_cross"; ARB_FOUND = "arbitrage_detected"
    MIDDLE_FOUND = "middle_found"; KELLY_THRESHOLD = "kelly_threshold"
    DRAWDOWN = "drawdown_alert"; HEDGE_TRIGGER = "hedge_trigger"
    MODEL_DRIFT = "model_drift"; ANOMALOUS_ODDS = "anomalous_odds"

# ===================================================================
# Data models
# ===================================================================

@dataclass
class BetLogEntry:
    """One row in Van Smith's notebook."""
    bet_id: str; date: str; sport: str; event: str; bet_type: str
    odds: float; stake: float; result: str = "pending"  # win/loss/push/pending
    profit_loss: float = 0.0; angle: str = ""; bookmaker: str = ""
    notes: str = ""; running_total: float = 0.0

@dataclass
class BettingSummary:
    """Aggregated statistics from the betting record."""
    total_bets: int = 0; wins: int = 0; losses: int = 0; pushes: int = 0
    win_pct: float = 0.0; roi: float = 0.0; total_staked: float = 0.0
    total_returned: float = 0.0; avg_odds: float = 0.0
    longest_win_streak: int = 0; longest_loss_streak: int = 0
    current_streak: Tuple[str, int] = ("none", 0)
    significance_level: SignificanceLevel = SignificanceLevel.RED
    p_value: float = 1.0; std_dev: float = 0.0

@dataclass
class BankrollSnapshot:
    """Current bankroll state."""
    current: float; peak: float; drawdown_pct: float
    max_drawdown_pct: float; recovery_time_days: float
    risk_of_ruin: float; recommended_unit_size: float
    kelly_fraction: float = 0.25; available: float = 0.0; exposure: float = 0.0

@dataclass
class ValueBetAlert:
    """A bet where model probability exceeds implied probability."""
    sport: str; event: str; market_type: str; selection: str
    best_odds: float; implied_prob: float; model_prob: float
    edge: float; kelly_stake: float; bookmaker: str; timestamp: str = ""

@dataclass
class SteamAlert:
    """A detected sharp-money move."""
    sport: str; event: str; market_type: str; selection: str
    books_moved: int; direction: str; magnitude_pct: float
    first_mover: str; timestamp: str = ""

@dataclass
class ArbOpportunity:
    """An arbitrage or middle opportunity."""
    sport: str; event: str; opportunity_type: str  # arb | middle
    profit_pct: float; legs: List[Dict[str, Any]]; timestamp: str = ""

@dataclass
class OpenPosition:
    """A currently-held futures or match-day bet."""
    sport: str; market: str; selection: str; stake: float
    opening_odds: float; current_odds: float
    current_value: float; unrealised_pnl: float
    hedge_triggered: bool = False

@dataclass
class ModelMetrics:
    """Model performance tracking."""
    brier_score: float = 0.0; log_loss: float = 0.0; calibration_error: float = 0.0
    sharpe_ratio: float = 0.0; sortino_ratio: float = 0.0
    recent_edge: float = 0.0; drift_detected: bool = False

# ===================================================================
# Van Smith's Digital Notebook (Concept #34)
# ===================================================================

class BettingNotebook:
    """Complete betting record tracker with filtering and statistics."""

    def __init__(self):
        self._bets: List[BetLogEntry] = []
        self._running_total: float = 0.0
        self._bet_counter: int = 0

    def record(self, sport, event, bet_type, odds, stake, result="pending",
               angle="", bookmaker="", notes=""):
        self._bet_counter += 1; pnl = 0.0
        if result == "win": pnl = stake * (odds - 1)
        elif result == "loss": pnl = -stake
        self._running_total += pnl
        entry = BetLogEntry(f"B{self._bet_counter:05d}", _utc_now().strftime("%Y-%m-%d %H:%M"),
                            sport, event, bet_type, odds, stake, result, round(pnl, 2),
                            angle, bookmaker, notes, round(self._running_total, 2))
        self._bets.append(entry); return entry

    def filter(self, sport=None, date_from=None, date_to=None,
               bet_type=None, angle=None, result=None) -> List[BetLogEntry]:
        bets = self._bets
        if sport: bets = [b for b in bets if b.sport == sport]
        if date_from: bets = [b for b in bets if b.date >= date_from]
        if date_to: bets = [b for b in bets if b.date <= date_to]
        if bet_type: bets = [b for b in bets if b.bet_type == bet_type]
        if angle: bets = [b for b in bets if b.angle == angle]
        if result: bets = [b for b in bets if b.result == result]
        return bets

    def summary(self, bets=None) -> BettingSummary:
        if bets is None: bets = self._bets
        if not bets: return BettingSummary()
        wins = sum(1 for b in bets if b.result == "win")
        losses = sum(1 for b in bets if b.result == "loss")
        pushes = sum(1 for b in bets if b.result == "push")
        total = wins + losses + pushes
        total_staked = sum(b.stake for b in bets)
        total_returned = sum(b.profit_loss + b.stake for b in bets if b.result == "win") + sum(0 for b in bets if b.result != "win")
        roi = (total_returned - total_staked) / total_staked * 100 if total_staked > 0 else 0
        win_pct = wins / (wins + losses) * 100 if (wins + losses) > 0 else 0
        avg_odds = sum(b.odds for b in bets) / len(bets) if bets else 0
        # Streaks
        lw, ll, cw, cl = 0, 0, 0, 0
        for b in bets:
            if b.result == "win": cw += 1; cl = 0; lw = max(lw, cw)
            elif b.result == "loss": cl += 1; cw = 0; ll = max(ll, cl)
        curr_dir = "win" if cw > 0 else "loss" if cl > 0 else "none"
        curr_streak = cw or cl
        # P-value and significance
        p_val = self._binomial_p(wins, wins + losses, 0.524) if (wins + losses) > 0 else 1.0
        sig = SignificanceLevel.GREEN if p_val < 0.05 else SignificanceLevel.YELLOW if p_val < 0.20 else SignificanceLevel.RED
        # Std dev
        profits = [b.profit_loss for b in bets if b.result in ("win","loss")]
        std = math.sqrt(sum((x - sum(profits)/len(profits))**2 for x in profits) / max(len(profits)-1, 1)) if len(profits) > 1 else 0
        return BettingSummary(total, wins, losses, pushes, round(win_pct, 1), round(roi, 2),
                              round(total_staked, 2), round(total_returned, 2), round(avg_odds, 2),
                              lw, ll, (curr_dir, curr_streak), sig, round(p_val, 4), round(std, 4))

    @staticmethod
    def _binomial_p(wins, n, p0):
        """Approximate binomial p-value via normal approx."""
        from math import sqrt, erf
        if n == 0 or p0 <= 0 or p0 >= 1: return 1.0
        p_hat = wins / n; se = sqrt(p0 * (1 - p0) / n)
        if se == 0: return 1.0
        z = (p_hat - p0) / se
        return 2 * (1 - 0.5 * (1 + erf(abs(z) / sqrt(2))))

    def to_rows(self, bets=None) -> List[Dict[str, Any]]:
        return [{"date": b.date, "sport": b.sport, "event": b.event, "bet_type": b.bet_type,
                 "odds": b.odds, "stake": b.stake, "result": b.result, "pnl": b.profit_loss,
                 "running_total": b.running_total, "angle": b.angle, "bookmaker": b.bookmaker}
                for b in (bets or self._bets)]


# ===================================================================
# Bankroll Manager (Concepts #31-32)
# ===================================================================

class BankrollManager:
    """Track bankroll, drawdowns, risk-of-ruin, and unit sizing."""

    def __init__(self, initial: float = 10000.0):
        self.initial = initial; self.current = initial; self._peak = initial
        self._history: List[Tuple[str, float]] = [(_utc_now().isoformat(), initial)]
        self._max_dd = 0.0; self._dd_start: Optional[str] = None
        self._recovery_days = 0.0; self._kelly_fraction = 0.25

    def add_profit(self, amount: float):
        self.current += amount
        if self.current > self._peak:
            if self._dd_start: self._recovery_days = (_utc_now() - datetime.fromisoformat(self._dd_start)).days
            self._peak = self.current; self._dd_start = None
        self._history.append((_utc_now().isoformat(), self.current))
        dd = (self._peak - self.current) / self._peak * 100 if self._peak > 0 else 0
        self._max_dd = max(self._max_dd, dd)
        if dd > 0 and not self._dd_start: self._dd_start = _utc_now().isoformat()

    def snapshot(self, notebook: Optional[BettingNotebook] = None) -> BankrollSnapshot:
        dd = (self._peak - self.current) / self._peak * 100 if self._peak > 0 else 0
        summary = notebook.summary() if notebook else BettingSummary()
        edge = summary.roi / 100.0
        ror = math.exp(-2.0 * edge * self.current / max(self.current * 0.02, 1.0)) if edge > 0 else 1.0
        exposure = sum(b.stake for b in (notebook._bets if notebook else []) if b.result == "pending")
        return BankrollSnapshot(round(self.current, 2), round(self._peak, 2), round(dd, 2),
                                round(self._max_dd, 2), round(self._recovery_days, 1),
                                round(ror, 4), round(self.current * 0.01, 2),
                                self._kelly_fraction, round(self.current - exposure, 2), round(exposure, 2))

    def unit_size_calculator(self, fraction: float = 0.01, max_pct: float = 0.05) -> Dict[str, Any]:
        unit = self.current * fraction; max_unit = self.current * max_pct
        return {"recommended": round(unit, 2), "max_allowed": round(max_unit, 2),
                "warning": unit > max_unit, "bankroll": round(self.current, 2)}

    def history_series(self, days: int = 30) -> List[Dict[str, Any]]:
        cutoff = (_utc_now() - timedelta(days=days)).isoformat()
        return [{"date": d, "balance": b} for d, b in self._history if d >= cutoff]


# ===================================================================
# Value Detector
# ===================================================================

class ValueDetector:
    """Compare model probability to implied probability to find edges."""

    def __init__(self, bankroll_mgr: BankrollManager):
        self._bm = bankroll_mgr

    def scan(self, odds_entries: List[Dict[str, Any]], model_probs: Dict[str, float],
             sport="", event="") -> List[ValueBetAlert]:
        alerts = []
        for entry in odds_entries:
            sel = entry.get("selection", ""); odds = entry.get("odds", 0)
            if odds <= 0 or sel not in model_probs: continue
            imp = 1.0 / odds; model = model_probs[sel]; edge = model - imp
            if edge > 0:
                kelly = self._kelly_stake(model, odds)
                alerts.append(ValueBetAlert(sport, event, entry.get("market_type",""), sel,
                                            odds, round(imp, 4), round(model, 4), round(edge, 4),
                                            round(kelly, 2), entry.get("bookmaker",""), _utc_now().isoformat()))
        return sorted(alerts, key=lambda a: a.edge, reverse=True)

    def overround_summary(self, entries: List[Dict[str, Any]]) -> Dict[str, float]:
        by_book = defaultdict(list)
        for e in entries: by_book[e.get("bookmaker","unknown")].append(e.get("odds", 0))
        return {bk: round(sum(1.0/o for o in odds if o > 0) - 1.0, 4) for bk, odds in by_book.items()}

    def edge_barchart(self, alerts: List[ValueBetAlert]) -> List[Dict[str, Any]]:
        return [{"selection": a.selection, "edge_pct": round(a.edge * 100, 2),
                 "kelly_stake": a.kelly_stake, "color": "green" if a.edge > 0.03 else "yellow"}
                for a in alerts]

    def _kelly_stake(self, prob, odds):
        b = odds - 1; f = (prob * b - (1 - prob)) / b if b > 0 else 0
        return self._bm.current * max(f, 0) * self._bm._kelly_fraction


# ===================================================================
# Line Movement Tracker (Concept #5)
# ===================================================================

class LineMovementTracker:
    """Track steam moves, RLM, and key-number crossings."""

    def __init__(self, sharp_books=None, square_books=None, key_numbers=None):
        self.sharp = sharp_books or ["pinnacle","circa","bookmaker_eu","betcris"]
        self.square = square_books or ["draftkings","fanduel","betmgm"]
        self._buffer: Dict[str, List[Tuple[float, str, float]]] = defaultdict(list)
        self._key_numbers = key_numbers or {"nfl": [3,7,10], "nba": [5,7], "mlb": [1.5],
                                            "nrl": [4,6,8,10,12], "afl": [6,12,18,24,30,36]}

    def push(self, sport, event, market_type, selection, bookmaker, new_odds, old_odds) -> List[Any]:
        alerts = []
        key = f"{event}:{market_type}:{selection}"
        self._buffer[key].append((time.time(), bookmaker, new_odds))
        now = time.time(); self._buffer[key] = [(t,b,o) for t,b,o in self._buffer[key] if now - t <= 300]

        # Steam move: 3+ sharp books moving same direction
        if bookmaker in self.sharp:
            sharp_moves = [(t,b,o) for t,b,o in self._buffer[key] if b in self.sharp and now - t <= 60]
            if len(sharp_moves) >= 3:
                dirs = ["shortened" if o < old_odds else "drifted" for _,_,o in sharp_moves]
                if len(set(dirs)) == 1:
                    alerts.append(SteamAlert(sport, event, market_type, selection, len(sharp_moves),
                                             dirs[0], round(abs(new_odds-old_odds)/old_odds*100, 2),
                                             self.sharp[0], _utc_now().isoformat()))

        # Key number crossing
        if market_type in ("SPREAD","LINE") and sport in self._key_numbers:
            for kn in self._key_numbers[sport]:
                old_dist = abs(old_odds - kn) if old_odds else 99
                new_dist = abs(new_odds - kn)
                if old_dist > 1.0 and new_dist < 0.5:
                    alerts.append({"type": "key_number_cross", "sport": sport, "number": kn, "event": event})

        return alerts

    def detect_rlm(self, event, market_type, selection, bookmaker_odds, betting_pct) -> bool:
        """RLM: line moves opposite to betting percentage."""
        prev = self._buffer.get(f"{event}:{market_type}:{selection}", [])
        if not prev: return False
        old_odds = prev[-1][2]; new_odds = bookmaker_odds
        if betting_pct > 70 and new_odds > old_odds: return True  # line moving away from favorite
        return False


# ===================================================================
# Arbitrage & Middling Scanner (Concept #15)
# ===================================================================

class ArbScanner:
    """Detect arbitrage and middle opportunities across bookmakers."""

    def scan_arb(self, market_odds: Dict[str, Dict[str, float]], total_stake=1000.0) -> List[ArbOpportunity]:
        """market_odds: {bookmaker: {selection: odds}}"""
        opps = []
        for bk1, odds1 in market_odds.items():
            for bk2, odds2 in market_odds.items():
                if bk1 == bk2: continue
                for sel, o1 in odds1.items():
                    remaining = {s: o for s, o in odds2.items() if s != sel}
                    for opp_sel, o2 in remaining.items():
                        inv = 1.0/o1 + 1.0/o2
                        if inv < 1.0:
                            s1 = total_stake / o1; s2 = total_stake / o2
                            opps.append(ArbOpportunity("","", "arb", round((1-inv)*100, 2),
                                        [{"selection": sel, "bookmaker": bk1, "odds": o1, "stake": round(s1,2)},
                                         {"selection": opp_sel, "bookmaker": bk2, "odds": o2, "stake": round(s2,2)}],
                                        _utc_now().isoformat()))
        return opps

    def scan_middle(self, spread_odds: Dict[str, Dict[str, float]]) -> List[ArbOpportunity]:
        """Detect middles: buy points on both sides."""
        opps = []
        bookmakers = list(spread_odds.keys())
        for i in range(len(bookmakers)):
            for j in range(i+1, len(bookmakers)):
                b1, b2 = bookmakers[i], bookmakers[j]
                for team in spread_odds[b1]:
                    if team in spread_odds[b2]:
                        s1, s2 = spread_odds[b1][team], spread_odds[b2][team]
                        if isinstance(s1, dict) and isinstance(s2, dict):
                            line1 = s1.get("line", 0); line2 = s2.get("line", 0)
                            if abs(line1 - line2) > 1.0:
                                opps.append(ArbOpportunity("","", "middle", round(abs(line1-line2),1),
                                            [{"team": team, "bookmaker": b1, "line": line1, "odds": s1.get("odds",0)},
                                             {"team": team, "bookmaker": b2, "line": line2, "odds": s2.get("odds",0)}],
                                            _utc_now().isoformat()))
        return opps


# ===================================================================
# Futures Portfolio View (Concept #38)
# ===================================================================

class FuturesPortfolio:
    """Track open futures positions and hedging opportunities."""

    def __init__(self, bankroll_mgr: BankrollManager):
        self._bm = bankroll_mgr; self._positions: List[OpenPosition] = []

    def add_position(self, sport, market, selection, stake, opening_odds, current_odds=None):
        if current_odds is None: current_odds = opening_odds
        cv = stake * (opening_odds / current_odds) if current_odds > 0 else stake
        self._positions.append(OpenPosition(sport, market, selection, stake, opening_odds,
                                            current_odds, round(cv, 2), round(cv - stake, 2)))

    def mark_to_market(self) -> Dict[str, Any]:
        total_val = sum(p.current_value for p in self._positions)
        total_pnl = sum(p.unrealised_pnl for p in self._positions)
        return {"positions": len(self._positions), "total_value": round(total_val, 2),
                "total_unrealised_pnl": round(total_pnl, 2), "hedging_candidates": self._hedge_candidates()}

    def _hedge_candidates(self) -> List[Dict[str, Any]]:
        from futures.future_markets import HedgingCalculator
        hc = HedgingCalculator(self._bm.current)
        candidates = []
        for p in self._positions:
            result = hc.analyze(p.stake, p.opening_odds, p.current_odds)
            if result.get("should_hedge"):
                candidates.append({"sport": p.sport, "selection": p.selection,
                                   "guaranteed_profit": result["guaranteed_profit"],
                                   "profit_fraction": result["profit_fraction"]})
        return candidates

    def update_odds(self, selection, new_odds):
        for p in self._positions:
            if p.selection == selection:
                p.current_odds = new_odds
                p.current_value = round(p.stake * p.opening_odds / new_odds, 2) if new_odds > 0 else p.stake
                p.unrealised_pnl = p.current_value - p.stake


# ===================================================================
# Model Performance Metrics
# ===================================================================

class ModelPerformanceTracker:
    """Track model calibration: Brier score, log loss, Sharpe, drift detection."""

    def __init__(self):
        self._predictions: List[Tuple[float, float, int]] = []  # (prob, odds, outcome)

    def record_prediction(self, model_prob, decimal_odds, won: bool):
        self._predictions.append((model_prob, decimal_odds, 1 if won else 0))

    def metrics(self) -> ModelMetrics:
        if not self._predictions: return ModelMetrics()
        # Brier score
        brier = sum((p - o) ** 2 for p, _, o in self._predictions) / len(self._predictions)
        # Log loss
        ll = -sum(o * math.log(max(p, 1e-15)) + (1-o) * math.log(max(1-p, 1e-15))
                  for p, _, o in self._predictions) / len(self._predictions)
        # Calibration error (binned)
        calibration = self._calibration_error()
        # Sharpe ratio (on P&L)
        pnls = [(1.0/odds * 2 - 1) if o == 1 else -1.0 for _, odds, o in self._predictions]
        avg = sum(pnls) / len(pnls); std = math.sqrt(sum((x-avg)**2 for x in pnls) / max(len(pnls)-1, 1))
        sharpe = avg / std * math.sqrt(len(pnls)) if std > 0 else 0
        # Drift detection
        recent = self._predictions[-50:] if len(self._predictions) >= 50 else self._predictions
        recent_edge = sum(1 for _, _, o in recent if o == 1) / len(recent) * 100 if recent else 0
        all_edge = sum(1 for _, _, o in self._predictions if o == 1) / len(self._predictions) * 100 if self._predictions else 0
        drift = abs(recent_edge - all_edge) > 10
        return ModelMetrics(round(brier, 4), round(ll, 4), round(calibration, 4),
                            round(sharpe, 4), round(sharpe * 0.85, 4), round(recent_edge, 2), drift)

    def _calibration_error(self, bins=10):
        if not self._predictions: return 0
        err = 0
        for i in range(bins):
            lo, hi = i/bins, (i+1)/bins
            bucket = [(p, o) for p, _, o in self._predictions if lo <= p <= hi]
            if bucket:
                avg_p = sum(p for p, _ in bucket) / len(bucket)
                avg_o = sum(o for _, o in bucket) / len(bucket)
                err += len(bucket) / len(self._predictions) * abs(avg_p - avg_o)
        return err


# ===================================================================
# Dashboard — unified console
# ===================================================================

class Dashboard:
    """The Professional's Console — integrates all analytics modules."""

    def __init__(self, bankroll: float = 10000.0):
        self.notebook = BettingNotebook()
        self.bankroll = BankrollManager(bankroll)
        self.value_detector = ValueDetector(self.bankroll)
        self.line_tracker = LineMovementTracker()
        self.arb_scanner = ArbScanner()
        self.futures = FuturesPortfolio(self.bankroll)
        self.model_tracker = ModelPerformanceTracker()
        self._alerts: List[Dict[str, Any]] = []
        self._config = self._default_config()

    # ---- Quick actions ----

    def record_bet(self, sport, event, bet_type, odds, stake, result, **kw):
        entry = self.notebook.record(sport, event, bet_type, odds, stake, result, **kw)
        if result in ("win","loss"):
            self.bankroll.add_profit(entry.profit_loss)
            self._check_alerts()
        return entry

    def scan_for_value(self, odds_entries, model_probs, sport="", event=""):
        alerts = self.value_detector.scan(odds_entries, model_probs, sport, event)
        self._alerts.extend([{"type": "value_bet", **a.__dict__} for a in alerts if a.edge > 0.02])
        return alerts

    # ---- Console output ----

    def console_overview(self) -> str:
        s = self.notebook.summary(); b = self.bankroll.snapshot(self.notebook); m = self.model_tracker.metrics()
        return "\n".join([
            "=== PROFESSIONAL CONSOLE ===",
            f"  Bankroll: ${b.current:,.2f}  |  Peak: ${b.peak:,.2f}  |  DD: {b.drawdown_pct:.1f}%  |  RoR: {b.risk_of_ruin:.3f}",
            "--- BETTING RECORD ---",
            f"  {s.total_bets} bets  |  {s.wins}-{s.losses}-{s.pushes}  |  {s.win_pct:.1f}%  |  ROI: {s.roi:+.2f}%",
            f"  Streak: {s.current_streak[1]} {s.current_streak[0]}  |  Sig: {s.significance_level.value.upper()}",
            "--- MODEL STATUS ---",
            f"  Brier: {m.brier_score:.4f}  |  Sharpe: {m.sharpe_ratio:.2f}  |  Edge: {s.win_pct - 52.38:+.1f}%",
        ])

    def alerts_today(self) -> List[Dict[str, Any]]:
        return [a for a in self._alerts if a.get("timestamp", "").startswith(_utc_now().strftime("%Y-%m-%d"))]

    def _check_alerts(self):
        s = self.notebook.summary()
        if s.significance_level == SignificanceLevel.GREEN: pass  # already fine
        b = self.bankroll.snapshot()
        if b.drawdown_pct > 20: self._alerts.append({"type": "drawdown", "pct": b.drawdown_pct, "timestamp": _utc_now().isoformat()})

    @staticmethod
    def _default_config():
        return {"refresh_interval_s": 30, "steam_threshold": 3, "arb_min_profit": 0.5,
                "kelly_default": 0.25, "drawdown_alert_pct": 20, "model_drift_threshold": 0.10}
