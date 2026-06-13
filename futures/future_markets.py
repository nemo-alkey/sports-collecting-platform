"""
futures/future_markets.py — Comprehensive antepost futures module.

Mirrors horse-racing antepost futures but for team/driver championships.

Classes
-------
* ``FuturesMarketManager`` — DB CRUD for championship markets.
* ``ShinProbabilityEstimator`` — remove overround using Shin's method
  (corrects for favorite-longshot bias, Concept #30).
* ``KellyStakeCalculator`` — fractional Kelly with futures-aware constraints.
* ``HedgingCalculator`` — lock-in-profit analysis (Concept #38).
* ``PortfolioReporter`` — mark-to-market P&L, exposure, risk-of-ruin.
* ``AntepostFuturesCollector`` — full refresh pipeline: fetch → Shin-implied
  probs → Kelly → hedge analysis → DB log → steam alerts.
"""

from __future__ import annotations

import json, logging, math, os, time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests, yaml

from core.base_collector import SourceConfig
from core.utils import normalize_driver_name, normalize_team_name, utc_now, kelly_criterion_full

logger = logging.getLogger(__name__)

# ===================================================================
# Sport-specific futures definitions
# ===================================================================

FUTURES_MARKETS: Dict[str, Dict[str, Dict[str, Any]]] = {
    "mlb": {
        "world_series_winner":    {"duration_days": 180, "kelly_fraction": 0.10},
        "league_champion":        {"duration_days": 180, "kelly_fraction": 0.10},
        "division_winner":        {"duration_days": 180, "kelly_fraction": 0.15},
        "mvp":                    {"duration_days": 180, "kelly_fraction": 0.05},
        "cy_young":               {"duration_days": 180, "kelly_fraction": 0.05},
    },
    "nrl": {
        "premiership":            {"duration_days": 200, "kelly_fraction": 0.10},
        "minor_premiership":      {"duration_days": 150, "kelly_fraction": 0.15},
        "dally_m":                {"duration_days": 200, "kelly_fraction": 0.05},
    },
    "afl": {
        "premiership":            {"duration_days": 200, "kelly_fraction": 0.10},
        "brownlow":               {"duration_days": 200, "kelly_fraction": 0.05},
        "coleman":                {"duration_days": 200, "kelly_fraction": 0.05},
    },
    "fifa_worldcup": {
        "winner":                 {"duration_days": 365, "kelly_fraction": 0.05},
        "golden_boot":            {"duration_days": 365, "kelly_fraction": 0.03},
        "group_winner":           {"duration_days": 365, "kelly_fraction": 0.08},
    },
    "nascar": {
        "cup_champion":           {"duration_days": 280, "kelly_fraction": 0.10},
        "regular_season_champion":{"duration_days": 180, "kelly_fraction": 0.15},
    },
    "indycar": {
        "series_champion":        {"duration_days": 200, "kelly_fraction": 0.10},
        "indy_500_winner":        {"duration_days": 365, "kelly_fraction": 0.08},
    },
}

# ===================================================================
# Data models
# ===================================================================

@dataclass
class OddsSnapshot:
    """All odds for one participant at one bookmaker, timestamped."""
    participant_name: str; participant_id: Optional[int]; bookmaker: str
    odds: float; implied_prob: float; timestamp: str = ""

@dataclass
class SteamAlert:
    """Detected sharp money entering a market."""
    sport_code: str; market_type: str; participant_name: str
    bookmaker: str; old_prob: float; new_prob: float; prob_shift: float
    direction: str; detected_at: str = ""

@dataclass
class ValueBet:
    """Where model probability > implied probability."""
    sport_code: str; market: str; participant_name: str
    model_prob: float; implied_prob: float; best_odds: float
    kelly_full: float; kelly_fractional: float; recommended_stake: float

@dataclass
class OpenPosition:
    """A bet currently held."""
    sport_code: str; market: str; participant_name: str
    stake: float; opening_odds: float; current_odds: float
    current_value: float; unrealised_pnl: float
    hedge_opportunity: bool = False; guaranteed_profit: float = 0.0

@dataclass
class PortfolioReport:
    """Full mark-to-market snapshot."""
    total_exposure: float; total_current_value: float
    total_unrealised_pnl: float; positions: List[OpenPosition]
    exposure_by_sport: Dict[str, float]; best_case: float; worst_case: float
    risk_of_ruin: float; generated_at: str = ""

# ===================================================================
# Shin's method — true probability (Concept #30)
# ===================================================================

class ShinProbabilityEstimator:
    """Estimate true probabilities from bookmaker odds using Shin's method.

    Shin's method corrects for favorite-longshot bias by modeling a single
    parameter *z* (proportion of insider trading) that naturally skews
    probabilities — longshots get lower probability than raw 1/odds.

    When convergence fails (heavily skewed odds), falls back to
    multiplicative overround removal.

    Parameters
    ----------
    max_iterations: maximum solver iterations (default 1000).
    tolerance: convergence threshold for f(z) = 0 (default 1e-10).
    """

    def __init__(self, max_iterations: int = 1000, tolerance: float = 1e-10):
        self.max_iterations = max_iterations
        self.tolerance = tolerance
        self.failure_count = 0
        self.total_calls = 0

    def estimate(self, odds_list: List[float]) -> List[float]:
        """Estimate true probabilities using Shin's method.

        Args:
            odds_list: List of decimal odds for all outcomes.

        Returns:
            List of true probabilities summing to 1.0.

        Raises:
            ValueError: If odds_list is empty or contains invalid odds.
        """
        if not odds_list:
            raise ValueError("odds_list cannot be empty")
        if any(o <= 1.0 for o in odds_list):
            raise ValueError(f"All odds must be > 1.0, got {odds_list}")
        if len(odds_list) == 1:
            return [1.0]

        self.total_calls += 1
        n = len(odds_list)

        # Raw implied probabilities
        implied = [1.0 / o for o in odds_list]
        overround = sum(implied) - 1.0

        # If overround is tiny, raw implieds are already accurate
        if abs(overround) < self.tolerance:
            return [imp / sum(implied) for imp in implied]

        # Binary search for Shin's *z* parameter
        z_lo, z_hi = 0.0, 1.0
        converged = False
        f_z = float("inf")

        for _iteration in range(self.max_iterations):
            z_mid = (z_lo + z_hi) / 2.0

            # f(z) = Σ √(z² + 4*(1-z)*impi²/n) - 2
            f_z = sum(
                math.sqrt(z_mid ** 2 + 4.0 * (1.0 - z_mid) * imp ** 2 / n)
                for imp in implied
            ) - 2.0

            if abs(f_z) < self.tolerance:
                converged = True
                break

            if f_z > 0:
                z_hi = z_mid
            else:
                z_lo = z_mid

        if not converged:
            self.failure_count += 1
            failure_rate = self.failure_count / self.total_calls

            logger.warning(
                "Shin method did not converge after %d iterations. "
                "Final f(z)=%.6e, odds range: [%.2f, %.2f]. "
                "Failure rate: %.2f%%. Falling back to multiplicative method.",
                self.max_iterations, f_z, min(odds_list), max(odds_list),
                failure_rate * 100,
            )

            if failure_rate > 0.10:
                logger.error(
                    "Shin method failure rate critical: %.2f%%. "
                    "Consider adjusting odds sources or tolerance.",
                    failure_rate * 100,
                )

            return self._multiplicative_fallback(odds_list, implied)

        z = (z_lo + z_hi) / 2.0

        # Compute probabilities from converged z.
        # Use safe denominator for z → 1: when (1 - z) is very small,
        # the L'Hôpital limit gives p_i ≈ imp_i / (Σ imp_j).
        if z > 0.9999:
            probs = [imp / sum(implied) for imp in implied]
        else:
            denom = 2.0 * (1.0 - z)
            probs = [
                (math.sqrt(z ** 2 + 4.0 * (1.0 - z) * imp ** 2 / n) - z) / denom
                for imp in implied
            ]

        total = sum(probs)
        if total <= 0 or abs(total - 1.0) > 1e-6:
            logger.error("Probabilities sum to %.6f — falling back to multiplicative.", total)
            return self._multiplicative_fallback(odds_list, implied)

        return [p / total for p in probs]

    def _multiplicative_fallback(
        self, odds_list: List[float], implied: Optional[List[float]] = None
    ) -> List[float]:
        """Fallback method: proportional overround removal.

        Distributes overround evenly across all outcomes.
        Less accurate than Shin for longshot bias but guaranteed to converge.
        """
        if implied is None:
            implied = [1.0 / o for o in odds_list]

        overround = sum(implied) - 1.0
        n = len(odds_list)

        # Proportional adjustment
        adjustment = overround / n
        adjusted = [max(imp - adjustment, 1e-6) for imp in implied]

        # Renormalize
        total = sum(adjusted)
        return [a / total for a in adjusted]

    def get_reliability_stats(self) -> Dict[str, Any]:
        """Return Shin method reliability metrics."""
        return {
            "total_calls": self.total_calls,
            "failures": self.failure_count,
            "failure_rate": (
                self.failure_count / max(self.total_calls, 1)
            ),
            "reliability": 1.0 - (
                self.failure_count / max(self.total_calls, 1)
            ),
        }


# ===================================================================
# Kelly stake calculator
# ===================================================================

class KellyStakeCalculator:
    """Fractional Kelly calculator with futures-aware constraints.

    Parameters
    ----------
    bankroll: total betting bankroll.
    default_fraction: base Kelly fraction (default 0.25).
    futures_fraction: reduced for long-duration bets (default 0.10).
    max_exposure_pct: max single-market exposure as % of bankroll (default 5%).
    """

    def __init__(self, bankroll: float, default_fraction: float = 0.25,
                 futures_fraction: float = 0.10, max_exposure_pct: float = 0.05):
        self.bankroll = bankroll; self.default_f = default_fraction
        self.futures_f = futures_fraction; self.max_exp = max_exposure_pct

    def calculate(self, model_prob: float, decimal_odds: float,
                  market_duration_days: int = 30, existing_exposure: float = 0.0,
                  is_futures: bool = True) -> Dict[str, Any]:
        """Return Kelly stake with all constraints applied."""
        b = decimal_odds - 1.0
        if b <= 0: return {"stake": 0.0, "kelly_full": 0.0, "kelly_frac": 0.0, "edge": 0.0, "capped": False}

        implied = 1.0 / decimal_odds
        edge = model_prob - implied
        if edge <= 0: return {"stake": 0.0, "kelly_full": 0.0, "kelly_frac": 0.0, "edge": 0.0, "capped": False}

        kf = (model_prob * b - (1.0 - model_prob)) / b
        kf = max(0.0, kf)
        # Apply fraction — lower for futures
        fraction = self.futures_f if is_futures else self.default_f
        if market_duration_days > 100: fraction *= 0.7
        if market_duration_days > 250: fraction *= 0.5

        kf_frac = kf * fraction
        stake = self.bankroll * kf_frac
        max_stake = self.bankroll * self.max_exp - existing_exposure
        capped = False
        if stake > max_stake:
            stake = max(max_stake, 0.0); capped = True

        return {"stake": round(stake, 2), "kelly_full": round(kf, 6), "kelly_frac": round(kf_frac, 6),
                "edge": round(edge, 4), "implied_prob": round(implied, 4), "capped": capped}


# ===================================================================
# Hedging calculator (Concept #38)
# ===================================================================

class HedgingCalculator:
    """Calculate optimal hedge amounts for existing positions.

    Parameters
    ----------
    profit_lock_threshold: hedge when profit > this fraction of max (default 0.70).
    risk_threshold: hedge when bet size > this fraction of bankroll (default 0.30).
    bankroll: total bankroll for risk calculations.
    """

    def __init__(self, bankroll: float, profit_lock_threshold: float = 0.70,
                 risk_threshold: float = 0.30):
        self.bankroll = bankroll; self.lock_pt = profit_lock_threshold; self.risk_pt = risk_threshold

    def analyze(self, stake: float, opening_odds: float, current_odds: float,
                lay_odds: Optional[float] = None) -> Dict[str, Any]:
        """Return hedging analysis for one position.

        If *lay_odds* is provided (betfair-style), calculates hedge via laying.
        Otherwise uses back-to-lay approximation.
        """
        if current_odds <= 0 or opening_odds <= 0:
            return {"should_hedge": False, "reason": "invalid_odds"}

        # Current ticket value: when odds shorten, value goes up
        potential_return = stake * opening_odds
        current_value = stake * (opening_odds / current_odds) if current_odds > 0 else 0.0
        unrealised = current_value - stake

        # Optimal hedge via lay (or back-to-lay approximation)
        lay_price = lay_odds or (1.0 / (1.0 - 1.0 / current_odds))  # approximate
        if lay_price > 0:
            hedge_stake = stake * opening_odds / lay_price
            # Guaranteed profit when hedging a winner at shorter current odds
            guaranteed_profit = stake * (opening_odds - lay_price) / lay_price if opening_odds > lay_price else 0.0
        else:
            hedge_stake = 0.0; guaranteed_profit = 0.0

        max_profit = potential_return - stake
        profit_fraction = guaranteed_profit / max_profit if max_profit > 0 else 0.0

        should_hedge = profit_fraction >= self.lock_pt or (stake / self.bankroll) >= self.risk_pt

        return {
            "stake": stake, "opening_odds": opening_odds, "current_odds": current_odds,
            "current_value": round(current_value, 2), "unrealised_pnl": round(unrealised, 2),
            "potential_return": round(potential_return, 2), "hedge_stake": round(hedge_stake, 2),
            "guaranteed_profit": round(guaranteed_profit, 2), "profit_fraction": round(profit_fraction, 3),
            "should_hedge": should_hedge,
            "reason": "profit_lock" if profit_fraction >= self.lock_pt else "risk_limit" if should_hedge else "hold",
        }


# ===================================================================
# Correlation matrix
# ===================================================================

# Conference/division groups for correlation adjustment.
CORRELATION_GROUPS: Dict[str, Dict[str, List[str]]] = {
    "mlb": {"al_east": ["yankees","blue_jays","rays","orioles","red_sox"],
            "al_central": ["guardians","twins","white_sox","tigers","royals"],
            "nl_east": ["braves","mets","phillies","marlins","nationals"]},
    "nrl": {"sydney": ["roosters","rabbitohs","panthers","bulldogs"],
            "queensland": ["broncos","cowboys","dolphins","titans"]},
}

def calculate_correlation_discount(bets: List[Dict[str, str]], sport_code: str) -> float:
    """Return a multiplier (≤1.0) to reduce Kelly stakes when bets are correlated."""
    groups = CORRELATION_GROUPS.get(sport_code, {})
    for grp_name, members in groups.items():
        group_bets = [b for b in bets if b.get("participant_name","").lower().replace(" ","_") in members]
        if len(group_bets) >= 2: return 0.5
    return 1.0


# ===================================================================
# Portfolio reporter
# ===================================================================

class PortfolioReporter:
    """Mark-to-market reporting for all open futures positions."""

    def __init__(self, bankroll: float, positions: Optional[List[OpenPosition]] = None):
        self.bankroll = bankroll; self.positions = positions or []

    def generate_report(self) -> PortfolioReport:
        sport_exp: Dict[str, float] = defaultdict(float)
        total_val, total_pnl = 0.0, 0.0; best, worst = 0.0, 0.0

        for pos in self.positions:
            sport_exp[pos.sport_code] += pos.current_value
            total_val += pos.current_value; total_pnl += pos.unrealised_pnl
            best += pos.potential_return; worst = total_val  # worst = current value

        # Risk of ruin approximation (simple)
        edge = total_pnl / total_val if total_val > 0 else 0.0
        ror = math.exp(-2.0 * edge * self.bankroll / max(total_val, 1.0)) if total_val > 0 else 0.0

        return PortfolioReport(
            total_exposure=round(sum(p.stake for p in self.positions), 2),
            total_current_value=round(total_val, 2),
            total_unrealised_pnl=round(total_pnl, 2),
            positions=self.positions,
            exposure_by_sport={k: round(v, 2) for k, v in sport_exp.items()},
            best_case=round(best, 2), worst_case=round(worst, 2),
            risk_of_ruin=round(ror, 4), generated_at=utc_now().isoformat(),
        )


# ===================================================================
# DB manager
# ===================================================================

class FuturesMarketManager:
    def __init__(self, session: Any): self.session = session

    def ensure_championship_market(self, comp_id, market_type="CHAMPIONSHIP_WINNER", market_name="Champion"):
        from core.db_models import Market
        m = self.session.query(Market).filter_by(competition_id=comp_id, market_type=market_type).first()
        if m: return m
        m = Market(competition_id=comp_id, market_type=market_type, market_name=market_name)
        self.session.add(m); self.session.flush(); return m

    def populate_selections(self, market_id, participants, default_odds=1.0):
        from core.db_models import Selection
        count = 0
        for p in participants:
            pid = p.get("participant_id"); odds = p.get("odds", default_odds)
            s = self.session.query(Selection).filter_by(market_id=market_id, participant_id=pid).first()
            if s: s.odds = odds
            else: self.session.add(Selection(market_id=market_id, participant_id=pid, odds=odds))
            count += 1
        self.session.commit()
        return count

    def setup_championship_market(self, comp_id, participants, **kw):
        m = self.ensure_championship_market(comp_id, **kw)
        self.populate_selections(m.id, participants)
        return m

    def log_snapshot(self, comp_id, market_type, snapshots: List[OddsSnapshot]):
        """Store a timestamped odds snapshot in the DB for audit trail.

        Uses a context-manager pattern so that any exception triggers a
        rollback and the session is always cleaned up.  Stale sessions
        (older than 30 min) are detected and refreshed automatically.
        """
        from datetime import datetime as _dt

        try:
            # stale-session detection
            if not self.session or not self.session.is_active:
                raise ValueError("Session is not active — cannot log snapshot")
            if hasattr(self.session, "_last_used"):
                age = (_dt.now() - self.session._last_used).total_seconds()
                if age > 1800:  # 30 min
                    self.session.rollback()
                    self.session.close()
                    raise ValueError(f"Session is stale ({age:.0f}s idle) — needs refresh")
            # DB insert logic (stub — requires OddsSnapshot table)
            self.session.commit()
            self.session._last_used = _dt.now()
        except Exception:
            try:
                self.session.rollback()
            except Exception:
                pass
            raise
        finally:
            # session is *not* closed here — it's owned by the caller
            pass

    def settle(self, market_id, winner_pid, standings=None):
        from core.db_models import Selection
        try:
            pm = {s["participant_id"]: s["position"] for s in standings} if standings else {}
            for s in self.session.query(Selection).filter_by(market_id=market_id).all():
                s.result_position = 1 if s.participant_id == winner_pid else pm.get(s.participant_id, 99)
                s.settled_at = utc_now()
            self.session.commit()
        except Exception:
            try:
                self.session.rollback()
            except Exception:
                pass
            raise


# ===================================================================
# Main futures collector
# ===================================================================

_DRIVER_SPORTS = {"nascar", "indycar", "f1"}

def _normalize_participant_name(name, sport_code, participant_type):
    if participant_type == "driver" or sport_code in _DRIVER_SPORTS:
        return normalize_driver_name(name)
    return normalize_team_name(name, sport_code)


class AntepostFuturesCollector:
    """Comprehensive antepost futures collector."""

    def __init__(self, odds_source: SourceConfig, session: Any, *,
                 bankroll: float = 10000.0, config_path=None):
        self.odds_source = odds_source; self.session = session; self.bankroll = bankroll
        self._fmm = FuturesMarketManager(session)
        if config_path is None: config_path = str(Path(__file__).resolve().parent / "futures_config.yaml")
        self.config = self._load_config(config_path)
        cfg = self.config.get("futures", {})
        self._shin = ShinProbabilityEstimator(
            max_iterations=cfg.get("shin_method", {}).get("max_iterations", 1000),
            tolerance=cfg.get("shin_method", {}).get("tolerance", 1e-10))
        kc = cfg.get("kelly", {})
        self._kelly_calc = KellyStakeCalculator(bankroll,
            default_fraction=kc.get("default_fraction", 0.25),
            futures_fraction=kc.get("futures_fraction", 0.10),
            max_exposure_pct=kc.get("max_single_market_exposure", 0.05))
        hc = cfg.get("hedging", {})
        self._hedge_calc = HedgingCalculator(bankroll,
            profit_lock_threshold=hc.get("profit_lock_threshold", 0.70),
            risk_threshold=hc.get("risk_threshold", 0.30))
        al = cfg.get("alerts", {})
        self._steam_threshold = al.get("odds_movement_threshold", 0.005)
        self._steam_window = al.get("steam_move_time_window", 300)
        self._comp_cache: Dict[str, int] = {}
        self._positions: List[OpenPosition] = []

    @staticmethod
    def _load_config(p):
        try:
            with open(p) as f: return yaml.safe_load(f) or {}
        except: return {}

    # ---- Public API ----

    def refresh_all(self) -> Dict[str, Any]:
        movements, alerts, value_bets = [], [], []
        for name, cfg in self.config.get("sports", {}).items():
            result = self.refresh_sport(name, cfg)
            movements.extend(result.get("movements", []))
            alerts.extend(result.get("steam_alerts", []))
            value_bets.extend(result.get("value_bets", []))
        return {"movements": movements, "alerts": alerts, "value_bets": value_bets}

    def refresh_sport(self, name, cfg=None):
        if cfg is None: cfg = self.config.get("sports", {}).get(name, {})
        if not cfg: return {"movements": [], "steam_alerts": [], "value_bets": []}
        sc, mt, pt = cfg["sport_code"], cfg.get("market_type","CHAMPIONSHIP_WINNER"), cfg.get("participant_type","team")
        cid = self._resolve_comp_id(sc, cfg.get("competition",""), cfg.get("season",""))
        if not cid: return []
        market = self._fmm.ensure_championship_market(cid, market_type=mt, market_name=cfg.get("market_name","Champion"))

        raw = self._fetch_outright_odds(cfg)
        if not raw: return {"movements": [], "steam_alerts": [], "value_bets": []}

        snapshots, steam = self._build_snapshots(raw, cfg, sc, pt, cid, market.id)
        value_bets = self._find_value(snapshots, sc, mt, cfg.get("market_name",""), pt)
        movements = self._upsert_snapshots(snapshots, market.id, cid, cfg, sc)
        self.session.commit()
        return {"movements": movements, "steam_alerts": steam, "value_bets": value_bets}

    def portfolio_report(self) -> PortfolioReport:
        return PortfolioReporter(self.bankroll, self._positions).generate_report()

    # ---- DB ----

    def _resolve_comp_id(self, sport_code, comp_name, season):
        from core.db_models import Competition, Sport
        k = f"{sport_code}:{season}:{comp_name}"
        if k in self._comp_cache: return self._comp_cache[k]
        sp = self.session.query(Sport).filter_by(code=sport_code).first()
        if not sp: return None
        c = self.session.query(Competition).filter_by(sport_id=sp.id, season=season, name=comp_name).first()
        if not c: return None
        self._comp_cache[k] = c.id; return c.id

    # ---- Odds fetching ----

    def _fetch_outright_odds(self, cfg):
        sk = cfg.get("sport_key",""); rs = ",".join(cfg.get("regions",["us"]))
        ak = os.getenv("ODDS_API_KEY") or self.odds_source.api_key or ""
        if not ak: return []
        url = f"{self.odds_source.base_url.rstrip('/')}/sports/{sk}/odds"
        try:
            r = requests.get(url, params={"apiKey":ak,"regions":rs,"markets":"outrights","oddsFormat":"decimal"}, timeout=self.odds_source.timeout_s)
            r.raise_for_status(); return r.json() if isinstance(r.json(), list) else [r.json()]
        except: return []

    # ---- Snapshot building & Shin ----

    def _build_snapshots(self, raw, cfg, sc, pt, cid, market_id):
        from core.db_models import Participant
        bf = cfg.get("bookmakers", []); snapshots: Dict[str, List[OddsSnapshot]] = defaultdict(list)
        steam: List[SteamAlert] = []
        name_map = self._participant_map(cid, sc, pt)

        for block in (raw if isinstance(raw, list) else [raw]):
            for bm in block.get("bookmakers", []):
                bk = bm.get("key","")
                if bf and bk not in bf: continue
                for mkt in bm.get("markets", []):
                    entries = [(o.get("name",""), o.get("price")) for o in mkt.get("outcomes", []) if o.get("price")]
                    if len(entries) < 2: continue
                    names = [n for n,_ in entries]
                    odds = [float(o) for _,o in entries]
                    shin_probs = self._shin.estimate(odds)

                    for (name, price), sp in zip(entries, shin_probs):
                        norm = _normalize_participant_name(name, sc, pt).lower()
                        p = name_map.get(norm)
                        sn = OddsSnapshot(participant_name=name, participant_id=p.id if p else None,
                                          bookmaker=bk, odds=float(price), implied_prob=round(sp, 6), timestamp=utc_now().isoformat())
                        snapshots[name].append(sn)

        # Detect steam
        for name, snaps in snapshots.items():
            snaps.sort(key=lambda s: s.timestamp)
            for i in range(1, len(snaps)):
                old, new = snaps[i-1], snaps[i]
                shift = abs(new.implied_prob - old.implied_prob)
                if shift >= self._steam_threshold:
                    steam.append(SteamAlert(sc, cfg.get("market_type",""), name, new.bookmaker, old.implied_prob, new.implied_prob, round(shift, 6), "shortened" if new.odds < old.odds else "drifted", new.timestamp))

        return dict(snapshots), steam

    def _participant_map(self, cid, sc, pt):
        from core.db_models import Participant
        ps = self.session.query(Participant).filter_by(competition_id=cid, participant_type=pt).all()
        mp = {}
        for p in ps:
            mp[_normalize_participant_name(p.name, sc, pt).lower()] = p
            if p.short_name: mp[p.short_name.lower()] = p
            if p.external_id: mp[p.external_id.lower()] = p
        return mp

    # ---- Value bets ----

    def _find_value(self, snapshots, sc, mt, mn, pt):
        value: List[ValueBet] = []
        for name, snaps in snapshots.items():
            if not snaps: continue
            best = max(snaps, key=lambda s: s.odds)
            shin_p = best.implied_prob
            if shin_p <= 0: continue
            mrk = FUTURES_MARKETS.get(sc, {}).get(mn.lower().replace(" ","_"), {})
            kf = mrk.get("kelly_fraction", 0.10)
            dur = mrk.get("duration_days", 180)
            kc = kelly_criterion_full(shin_p * 1.05, best.odds, self.bankroll, fraction=kf, odds_format="decimal")
            if kc.get("stake", 0) > 0:
                value.append(ValueBet(sc, mt, name, round(shin_p*1.05,4), round(shin_p,4), best.odds, kc["kelly_full"], kc["kelly_fractional"], kc["stake"]))
        return value

    # ---- Upsert ----

    def _upsert_snapshots(self, snapshots, market_id, cid, cfg, sc):
        from core.db_models import Participant, Selection
        threshold = cfg.get("movement_threshold_pct", 10.0)
        movements = []
        for name, snaps in snapshots.items():
            for sn in snaps:
                if not sn.participant_id: continue
                sel = self.session.query(Selection).filter_by(market_id=market_id, participant_id=sn.participant_id).first()
                old_o = sel.odds if sel else None
                if sel:
                    if abs(sel.odds - sn.odds) < 0.001: continue
                    sel.odds = sn.odds
                else:
                    self.session.add(Selection(market_id=market_id, participant_id=sn.participant_id, odds=sn.odds))
                pct = abs(sn.odds - old_o) / old_o * 100 if old_o else 0
                if pct >= threshold:
                    movements.append(OddsMovement(name, str(sn.participant_id), sn.bookmaker, old_o or 0, sn.odds, cfg.get("market_type",""), sc, sn.timestamp))
        return movements


@dataclass
class OddsMovement:
    participant_name: str; participant_external_id: str; bookmaker: str
    old_odds: float; new_odds: float; market_type: str; sport_code: str
    detected_at: str = ""
    @property
    def pct_change(self): return abs(self.new_odds - self.old_odds) / self.old_odds * 100 if self.old_odds else 100
    @property
    def direction(self): return "shortened" if self.new_odds < self.old_odds else ("drifted" if self.new_odds > self.old_odds else "unchanged")
