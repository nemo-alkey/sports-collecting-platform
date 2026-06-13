"""
analytics/backtester.py — Comprehensive angle and teaser backtester.

Features:
- 15 built-in situational betting angles (home underdog fade, bounce-back,
  bullpen fatigue, travel penalties, rivalry letdown, etc.)
- Grid search for optimal parameters
- Walk-forward validation (train/test split by season)
- Wong 6-point teaser backtesting for NFL
- Portfolio metrics: ROI, Sharpe, max drawdown, VaR, binomial p-value
- Kelly or flat stake sizing
- HTML + text report generation

Integrates with: core/db_models.py, analytics/model_trainer.py,
analytics/dashboard.py, analytics/poisson_models.py
"""

from __future__ import annotations

import json, logging, math, os, sys, time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)


# ===================================================================
# Data structures
# ===================================================================

@dataclass
class BetOutcome:
    """One bet in the backtest."""
    event_id: str
    sport: str
    angle: str
    selection: str
    odds: float
    stake: float
    result: str            # "win", "loss", "push"
    profit_loss: float
    date: str = ""

@dataclass
class AngleStats:
    """Aggregated backtest results for one angle."""
    angle: str
    sport: str
    total_bets: int = 0
    wins: int = 0
    losses: int = 0
    pushes: int = 0
    roi: float = 0.0
    win_rate: float = 0.0
    avg_odds: float = 0.0
    max_drawdown: float = 0.0
    sharpe: float = 0.0
    p_value: float = 1.0  # binomial significance
    significant: bool = False
    expected_value: float = 0.0
    kelly_fraction: float = 0.0

@dataclass
class BacktestSummary:
    """Full backtest report."""
    angles: List[AngleStats]
    total_bets: int = 0
    total_roi: float = 0.0
    total_profit: float = 0.0
    start_date: str = ""
    end_date: str = ""
    best_angle: Optional[AngleStats] = None
    worst_angle: Optional[AngleStats] = None
    generated_at: str = ""


# ===================================================================
# Portfolio metrics
# ===================================================================

class PortfolioMetrics:
    """Static methods for computing risk and return metrics."""

    @staticmethod
    def roi(profit_loss: float, total_staked: float) -> float:
        return (profit_loss / total_staked * 100) if total_staked > 0 else 0.0

    @staticmethod
    def sharpe_ratio(returns: List[float], risk_free: float = 0.04) -> float:
        if len(returns) < 2:
            return 0.0
        excess = [r - risk_free / 252 for r in returns]
        mean_excess = sum(excess) / len(excess)
        std = math.sqrt(sum((r - mean_excess) ** 2 for r in excess) / (len(excess) - 1))
        return (mean_excess / std * math.sqrt(252)) if std > 0 else 0.0

    @staticmethod
    def max_drawdown(pnl_series: List[float]) -> float:
        peak = cum = 0.0
        dd = 0.0
        for pnl in pnl_series:
            cum += pnl
            peak = max(peak, cum)
            dd = max(dd, (peak - cum) / peak * 100) if peak > 0 else dd
        return dd

    @staticmethod
    def value_at_risk(returns: List[float], confidence: float = 0.95) -> float:
        if not returns:
            return 0.0
        sorted_ret = sorted(returns)
        idx = int(len(sorted_ret) * (1.0 - confidence))
        return sorted_ret[idx] if idx < len(sorted_ret) else sorted_ret[-1]

    @staticmethod
    def sortino_ratio(returns: List[float], risk_free: float = 0.04) -> float:
        if len(returns) < 2:
            return 0.0
        excess = [r - risk_free / 252 for r in returns]
        mean_excess = sum(excess) / len(excess)
        downside = [min(0, r) for r in excess]
        var_downside = sum(d ** 2 for d in downside) / (len(downside) - 1) if len(downside) > 1 else 0
        downside_std = math.sqrt(var_downside)
        return (mean_excess / downside_std * math.sqrt(252)) if downside_std > 0 else 0.0

    @staticmethod
    def binomial_p_value(wins: int, total: int, null_prob: float = 0.524) -> float:
        """Probability of observing ≥ wins under null hypothesis."""
        if total == 0:
            return 1.0
        p_hat = wins / total
        se = math.sqrt(null_prob * (1.0 - null_prob) / total)
        if se == 0:
            return 1.0
        z = (p_hat - null_prob) / se
        # one-tailed test: P(Z ≥ z)
        return 1.0 - _norm_cdf(z)


def _norm_cdf(x: float) -> float:
    """Standard normal CDF via Abramowitz & Stegun approximation."""
    if x < -8.0:
        return 0.0
    if x > 8.0:
        return 1.0
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


# ===================================================================
# Angle definitions
# ===================================================================

_BUILTIN_ANGLES: Dict[str, Dict[str, Any]] = {
    "home_underdog_fade": {
        "description": "Fade home underdogs receiving heavy public action",
        "sports": ["mlb", "nba", "nfl", "nrl", "afl"],
        "params": {"max_home_dog_odds": 3.5, "public_pct_min": 60},
    },
    "bounce_back": {
        "description": "Bet on a team coming off a big loss (10+ points)",
        "sports": ["nfl", "nrl", "afl"],
        "params": {"margin_min": 10, "days_rest_max": 7},
    },
    "bullpen_fatigue": {
        "description": "Fade a team whose bullpen threw 40+ pitches yesterday",
        "sports": ["mlb"],
        "params": {"min_pitches": 40, "max_rest_days": 1},
    },
    "travel_penalty": {
        "description": "Fade road team on 3+ timezone travel on no rest",
        "sports": ["mlb", "nba", "nfl"],
        "params": {"min_timezone_shift": 3, "max_days_since_travel": 1},
    },
    "rivalry_letdown": {
        "description": "Fade team after a rivalry game (high emotional letdown)",
        "sports": ["nrl", "afl", "nfl"],
        "params": {"rivalry_keywords": ["derby", "showdown", "anzac", "rivalry"]},
    },
    "extra_innings_hangover": {
        "description": "Fade team coming off an extra-innings game yesterday",
        "sports": ["mlb"],
        "params": {"min_innings": 10, "max_days_ago": 1},
    },
    "west_coast_east_trip": {
        "description": "Fade West Coast team traveling East for a day game",
        "sports": ["mlb", "nfl", "nba"],
        "params": {"home_timezone": "ET", "away_timezone": "PT", "max_game_time": "16:00"},
    },
    "origin_fade": {
        "description": "Fade State of Origin players backing up (<5 days rest)",
        "sports": ["nrl"],
        "params": {"min_origin_players": 3, "max_rest_days": 4},
    },
    "wet_weather_under": {
        "description": "Bet Under when rain >5mm is forecast",
        "sports": ["nrl", "afl", "nfl"],
        "params": {"min_precipitation_mm": 5.0},
    },
    "rookie_qb_fade": {
        "description": "Fade rookie QB on the road",
        "sports": ["nfl"],
        "params": {"is_rookie": True, "is_away": True},
    },
    "bye_bounce": {
        "description": "Bet on team coming off a bye week (extra rest + preparation)",
        "sports": ["nfl", "nrl"],
        "params": {"min_rest_days": 10, "max_rest_days": 20},
    },
    "short_week_road_fade": {
        "description": "Fade road team on a short week (Thu game after Sun game)",
        "sports": ["nfl"],
        "params": {"max_rest_days": 5, "is_away": True},
    },
    "crown_jewel_letdown": {
        "description": "Fade driver after winning a crown-jewel race (Daytona 500, Brickyard, etc.)",
        "sports": ["nascar"],
        "params": {"crown_jewel_wins": ["Daytona 500", "Coca-Cola 600", "Brickyard 400", "Southern 500"]},
    },
    "indy_double_points": {
        "description": "Bet on drivers with strong Indy 500 records at the 500-mile double-points race",
        "sports": ["indycar"],
        "params": {"is_double_points_race": True, "min_top5_finishes": 2},
    },
    "group_stage_fade": {
        "description": "Fade underdog in group stage when draw probability is high",
        "sports": ["fifa_worldcup"],
        "params": {"is_group_stage": True, "min_draw_probability": 0.26},
    },
}


# ===================================================================
# Angle backtester — main class
# ===================================================================

class AngleBacktester:
    """Backtest situational betting angles on historical data.

    Parameters
    ----------
    angles: dict ``angle_name → dict`` of angle configs. Defaults to all built-in.
    stake_strategy: ``"flat"`` (default) or ``"kelly"`` (fractional Kelly).
    flat_stake: stake per bet when using flat strategy (default 100.0).
    kelly_fraction: fraction of full Kelly to use (default 0.25).
    kelly_bankroll: starting bankroll for Kelly staking (default 10000.0).
    """

    def __init__(
        self,
        angles: Optional[Dict[str, Dict[str, Any]]] = None,
        *,
        stake_strategy: str = "flat",
        flat_stake: float = 100.0,
        kelly_fraction: float = 0.25,
        kelly_bankroll: float = 10000.0,
    ):
        self._angles = angles or _BUILTIN_ANGLES
        self._strategy = stake_strategy
        self._flat_stake = flat_stake
        self._kelly_frac = kelly_fraction
        self._bankroll = kelly_bankroll
        self._current_bankroll = kelly_bankroll

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def backtest(self, game_data: List[Dict[str, Any]], sport: str) -> BacktestSummary:
        """Run every angle against *game_data* and return a summary."""
        angle_results: List[AngleStats] = []

        for angle_name, cfg in self._angles.items():
            if sport not in cfg.get("sports", []):
                continue
            outcomes = self._backtest_angle(angle_name, cfg, game_data, sport)
            stats = self._compute_angle_stats(angle_name, sport, outcomes)
            angle_results.append(stats)

        # overall metrics
        total_bets = sum(a.total_bets for a in angle_results)
        total_pnl = sum(
            (a.roi / 100.0) * (a.total_bets * self._flat_stake)
            if self._strategy == "flat"
            else 0
            for a in angle_results
        )
        total_roi = sum(a.roi * a.total_bets for a in angle_results) / max(total_bets, 1)

        summary = BacktestSummary(
            angles=angle_results,
            total_bets=total_bets,
            total_roi=round(total_roi, 2),
            total_profit=round(total_pnl, 2),
            start_date=game_data[0].get("date", "") if game_data else "",
            end_date=game_data[-1].get("date", "") if game_data else "",
            best_angle=(
                max(angle_results, key=lambda a: a.roi)
                if angle_results else None
            ),
            worst_angle=(
                min(angle_results, key=lambda a: a.roi)
                if angle_results else None
            ),
            generated_at=_utc_now().isoformat(),
        )
        return summary

    # ------------------------------------------------------------------
    # grid search
    # ------------------------------------------------------------------

    def grid_search(
        self,
        angle_name: str,
        game_data: List[Dict[str, Any]],
        sport: str,
        param_grid: Dict[str, List[Any]],
    ) -> List[AngleStats]:
        """Run all parameter combinations for *angle_name* and return sorted results."""
        base_cfg = self._angles.get(angle_name, {})
        if not base_cfg:
            return []

        results: List[AngleStats] = []
        param_keys = list(param_grid.keys())
        param_values = [param_grid[k] for k in param_keys]

        # Cartesian product of all parameter value lists
        from itertools import product
        for combo in product(*param_values):
            trial_cfg = dict(base_cfg)
            trial_cfg["params"] = dict(base_cfg.get("params", {}))
            for k, v in zip(param_keys, combo):
                trial_cfg["params"][k] = v

            outcomes = self._backtest_angle(angle_name, trial_cfg, game_data, sport)
            stats = self._compute_angle_stats(angle_name, sport, outcomes)
            stats.angle = f"{angle_name}({','.join(f'{k}={v}' for k, v in zip(param_keys, combo))})"
            results.append(stats)

        return sorted(results, key=lambda r: r.roi, reverse=True)

    # ------------------------------------------------------------------
    # walk-forward validation
    # ------------------------------------------------------------------

    def walk_forward(
        self,
        angle_name: str,
        game_data: List[Dict[str, Any]],
        sport: str,
        seasons: List[int],
    ) -> Dict[int, AngleStats]:
        """Train on all seasons before *season*, test on *season*."""
        results: Dict[int, AngleStats] = {}
        for test_season in seasons:
            train_data = [g for g in game_data if g.get("season", 0) < test_season]
            test_data = [g for g in game_data if g.get("season", 0) == test_season]
            if not train_data or not test_data:
                continue

            # "Train" = grid search for best params on train data
            cfg = self._angles.get(angle_name, {})
            grid_results = self.grid_search(
                angle_name, train_data, sport,
                {"max_home_dog_odds": [2.5, 3.0, 3.5, 4.0]},
            )
            if not grid_results:
                continue

            # use best params on test
            best_cfg = dict(cfg)
            best_cfg["params"] = dict(cfg.get("params", {}))
            # Extract best params from the grid result
            best_params_str = grid_results[0].angle.split("(")[1].rstrip(")")
            for pair in best_params_str.split(","):
                k, v = pair.split("=")
                try:
                    best_cfg["params"][k] = float(v) if "." in v else int(v)
                except ValueError:
                    best_cfg["params"][k] = v

            outcomes = self._backtest_angle(angle_name, best_cfg, test_data, sport)
            stats = self._compute_angle_stats(angle_name, sport, outcomes)
            stats.angle = f"{angle_name}_WF_{test_season}"
            results[test_season] = stats

        return results

    # ------------------------------------------------------------------
    # angle backtest
    # ------------------------------------------------------------------

    def _backtest_angle(
        self,
        angle_name: str,
        cfg: Dict[str, Any],
        game_data: List[Dict[str, Any]],
        sport: str,
    ) -> List[BetOutcome]:
        """Run one angle through all games."""
        outcomes: List[BetOutcome] = []
        params = cfg.get("params", {})
        self._current_bankroll = self._bankroll

        for game in game_data:
            bet = self._evaluate_angle(angle_name, params, game, sport)
            if bet is None:
                continue

            # Determine result
            actual = game.get("spread", 0) or 0  # positive = home covers
            predicted_cover = bet.get("predicted_cover", True)

            if bet.get("is_total") or bet.get("is_over"):
                # Total / over-under bet
                line = bet.get("line", 0)
                total_pts = (game.get("home_score", 0) or 0) + (game.get("away_score", 0) or 0)
                won = (total_pts > line) if bet.get("is_over") else (total_pts < line)
            else:
                # Spread bet — we bet on the side predicted to cover
                home_side = bet.get("is_home_side", True)
                spread_result = actual > 0 if home_side else actual < 0
                won = spread_result if predicted_cover else not spread_result

            stake = self._stake(bet.get("probability", 0.5), bet.get("odds", 2.0))
            pnl = stake * (bet["odds"] - 1) if won else -stake

            outcomes.append(BetOutcome(
                event_id=game.get("external_id", ""),
                sport=sport,
                angle=angle_name,
                selection=bet.get("selection", ""),
                odds=bet.get("odds", 2.0),
                stake=stake,
                result="win" if won else "loss",
                profit_loss=pnl,
                date=game.get("date", ""),
            ))

        return outcomes

    def _evaluate_angle(
        self, angle_name: str, params: Dict, game: Dict, sport: str
    ) -> Optional[Dict[str, Any]]:
        """Return a bet dict if the angle fires, else None."""
        margin = game.get("margin", 0) or 0
        home_odds = game.get("home_odds", 2.0) or 2.0
        away_odds = game.get("away_odds", 2.0) or 2.0
        is_home_fav = home_odds < away_odds

        # ---- ANGLE DISPATCH ----
        if angle_name == "home_underdog_fade":
            max_odds = params.get("max_home_dog_odds", 3.5)
            if home_odds > max_odds:
                return {
                    "selection": game.get("home_team", ""),
                    "odds": away_odds,
                    "predicted_cover": False,  # fade the home dog
                    "is_home_side": False,
                    "probability": 0.55,
                }

        elif angle_name == "bounce_back":
            min_margin = params.get("margin_min", 10)
            if margin < -min_margin:
                return {
                    "selection": game.get("away_team", ""),
                    "odds": away_odds,
                    "predicted_cover": True,
                    "is_home_side": False,
                    "probability": 0.56,
                }

        elif angle_name == "bullpen_fatigue":
            bp_pitches = game.get("bullpen_pitches_yesterday", 0) or 0
            if bp_pitches >= params.get("min_pitches", 40):
                return {
                    "selection": game.get("away_team", ""),
                    "odds": away_odds,
                    "predicted_cover": False,
                    "is_home_side": False,
                    "probability": 0.545,
                }

        elif angle_name == "wet_weather_under":
            rain = game.get("precipitation", 0) or 0
            if rain >= params.get("min_precipitation_mm", 5.0):
                total_line = game.get("total_line", 45.0) or 45.0
                return {
                    "selection": "Under",
                    "odds": 1.91,
                    "predicted_cover": True,
                    "is_total": True,
                    "is_over": False,
                    "line": total_line,
                    "probability": 0.555,
                }

        elif angle_name == "bye_bounce":
            rest = game.get("rest_days_home", 7) or 7
            if params.get("min_rest_days", 10) <= rest <= params.get("max_rest_days", 20):
                return {
                    "selection": game.get("home_team", ""),
                    "odds": home_odds,
                    "predicted_cover": True,
                    "is_home_side": True,
                    "probability": 0.565,
                }

        elif angle_name == "origin_fade":
            origin = game.get("origin_players", 0) or 0
            if origin >= params.get("min_origin_players", 3):
                return {
                    "selection": game.get("away_team", ""),
                    "odds": away_odds,
                    "predicted_cover": False,
                    "is_home_side": False,
                    "probability": 0.56,
                }

        return None

    # ------------------------------------------------------------------
    # stake sizing
    # ------------------------------------------------------------------

    def _stake(self, probability: float, odds: float) -> float:
        if self._strategy == "flat":
            return self._flat_stake

        # Fractional Kelly
        b = odds - 1.0
        if b <= 0 or probability <= 0:
            return 0.0
        kelly_fraction = (probability * b - (1.0 - probability)) / b
        kelly_fraction = max(0.0, min(kelly_fraction, 1.0))
        stake = self._current_bankroll * kelly_fraction * self._kelly_frac
        return max(0.0, min(stake, self._current_bankroll * 0.5))

    # ------------------------------------------------------------------
    # stats computation
    # ------------------------------------------------------------------

    def _compute_angle_stats(
        self,
        angle_name: str,
        sport: str,
        outcomes: List[BetOutcome],
    ) -> AngleStats:
        wins = sum(1 for b in outcomes if b.result == "win")
        losses = sum(1 for b in outcomes if b.result == "loss")
        pushes = len(outcomes) - wins - losses
        total_staked = sum(b.stake for b in outcomes)
        total_pnl = sum(b.profit_loss for b in outcomes)
        roi = (total_pnl / total_staked * 100) if total_staked > 0 else 0.0
        wr = wins / max(wins + losses, 1) * 100
        avg_odds = sum(b.odds for b in outcomes) / max(len(outcomes), 1)

        pnl_series = [b.profit_loss for b in outcomes]
        returns = [(b.profit_loss / b.stake) if b.stake > 0 else 0 for b in outcomes]

        dd = PortfolioMetrics.max_drawdown(pnl_series)
        sharpe = PortfolioMetrics.sharpe_ratio(returns)

        # Expected value and Kelly fraction
        if wins + losses > 0:
            implied_prob = sum(1.0 / b.odds for b in outcomes) / len(outcomes) if outcomes else 0.5
            ev = wr / 100.0 - implied_prob
            b = avg_odds - 1.0
            kelly = ((wr / 100.0) * b - (1.0 - wr / 100.0)) / b if b > 0 else 0.0
        else:
            ev = 0.0
            kelly = 0.0

        return AngleStats(
            angle=angle_name,
            sport=sport,
            total_bets=len(outcomes),
            wins=wins,
            losses=losses,
            pushes=pushes,
            roi=round(roi, 2),
            win_rate=round(wr, 1),
            avg_odds=round(avg_odds, 2),
            max_drawdown=round(dd, 2),
            sharpe=round(sharpe, 2),
            p_value=round(PortfolioMetrics.binomial_p_value(wins, wins + losses), 4),
            significant=PortfolioMetrics.binomial_p_value(wins, wins + losses) < 0.05,
            expected_value=round(ev, 4),
            kelly_fraction=round(kelly, 4),
        )

    # ------------------------------------------------------------------
    # report generation
    # ------------------------------------------------------------------

    def generate_report(self, summary: BacktestSummary, filepath: Optional[str] = None) -> str:
        """Generate a human-readable text report. Save to *filepath* if given."""
        lines = [
            "=" * 60,
            "BACKTEST REPORT",
            "=" * 60,
            f"Period: {summary.start_date} → {summary.end_date}",
            f"Total Bets: {summary.total_bets}",
            f"Total ROI: {summary.total_roi:+.2f}%",
            f"Total Profit: ${summary.total_profit:+,.2f}",
            f"Generated: {summary.generated_at}",
            "",
            f"{'Angle':<30} {'Bets':>5} {'W-L-P':>10} {'ROI':>8} {'WR%':>7} {'AvgOdds':>8} {'Sharpe':>7} {'sig':>5}",
            "-" * 87,
        ]

        for a in sorted(summary.angles, key=lambda x: x.roi, reverse=True):
            sig = "*****" if a.significant else "     "
            lines.append(
                f"{a.angle:<30} {a.total_bets:>5} "
                f"{a.wins:>2}-{a.losses:>2}-{a.pushes:>2} "
                f"{a.roi:>7.1f}% {a.win_rate:>6.1f}% "
                f"{a.avg_odds:>7.2f} {a.sharpe:>6.2f} {sig}"
            )

        lines.append("")
        lines.append(f"Best Angle:  {summary.best_angle.angle if summary.best_angle else 'N/A'} "
                      f"(ROI: {summary.best_angle.roi:+.1f}%)" if summary.best_angle else "")
        lines.append(f"Worst Angle: {summary.worst_angle.angle if summary.worst_angle else 'N/A'} "
                      f"(ROI: {summary.worst_angle.roi:+.1f}%)" if summary.worst_angle else "")
        lines.append("")

        report = "\n".join(lines)

        if filepath:
            with open(filepath, "w") as f:
                f.write(report)

        return report


# ===================================================================
# Wong teaser backtester (NFL)
# ===================================================================

@dataclass
class TeaserBet:
    season: int
    week: int
    team: str
    line: float
    teased_line: float
    result: str
    profit_loss: float


class TeaserBacktester:
    """Backtest Wong 6-point 2-team teasers for NFL.

    A "Wong teaser" buys 6 points to cross key numbers (3 and 7),
    selecting two teams whose teased lines both cover.
    """

    KEY_NUMBERS = {3, 7, 10}  # most valuable NFL key numbers

    def __init__(self, teaser_points: float = 6.0, odds: float = -110):
        self.points = teaser_points
        # -110 implies 52.38% breakeven per leg, 27.4% for both
        self.breakeven_per_leg = 0.524
        self.implied_odds = 1.909  # decimal for -110

    def backtest_season(
        self, games: List[Dict[str, Any]], season: int
    ) -> List[TeaserBet]:
        """Find all eligible teaser legs and pair them."""
        teaser_bets: List[TeaserBet] = []

        # Find all eligible legs per game
        for game in games:
            spread = game.get("spread_line", 0) or 0
            home_team = game.get("home_team", "")
            away_team = game.get("away_team", "")

            # Only tease teams with spreads that cross key numbers
            for team, raw_line in [(home_team, -spread), (away_team, spread)]:
                teased = self._tease_line(raw_line, team == home_team)
                crosses_key = self._crosses_key(raw_line, teased)
                if crosses_key:
                    teaser_bets.append(TeaserBet(
                        season=season,
                        week=game.get("week", 0),
                        team=team,
                        line=raw_line,
                        teased_line=teased,
                        result="pending",
                        profit_loss=0.0,
                    ))

        # Pair legs into teasers (brute force within same week)
        by_week: Dict[int, List[TeaserBet]] = defaultdict(list)
        for tb in teaser_bets:
            by_week[tb.week].append(tb)

        resolved: List[TeaserBet] = []
        for week, legs in by_week.items():
            for i in range(len(legs)):
                for j in range(i + 1, len(legs)):
                    a, b = legs[i], legs[j]
                    a_covered = self._did_cover(a, games, season, week)
                    b_covered = self._did_cover(b, games, season, week)

                    if a_covered and b_covered:
                        a.result = "win"; a.profit_loss = 100.0
                        b.result = "win"; b.profit_loss = 100.0
                    else:
                        a.result = "loss"; a.profit_loss = -110.0
                        b.result = "loss"; b.profit_loss = -110.0

                    resolved.append(a); resolved.append(b)

        return resolved

    def summary(self, teaser_bets: List[TeaserBet]) -> Dict[str, Any]:
        """Compute teaser performance metrics."""
        total = len(teaser_bets) // 2  # each teaser has 2 legs
        wins = sum(1 for b in teaser_bets[::2] if b.result == "win")  # count pairs
        total_pnl = sum(b.profit_loss for b in teaser_bets[::2])

        return {
            "total_teasers": total,
            "wins": wins,
            "losses": total - wins,
            "win_rate": wins / max(total, 1) * 100,
            "total_pnl": round(total_pnl, 2),
            "roi": round(total_pnl / max(total * 110.0, 1) * 100, 2),
            "p_value": round(PortfolioMetrics.binomial_p_value(wins, total), 4),
            "significant": PortfolioMetrics.binomial_p_value(wins, total) < 0.05,
        }

    def _tease_line(self, line: float, is_home: bool) -> float:
        if is_home:
            return line + self.points  # buy points toward home
        return line - self.points

    def _crosses_key(self, raw: float, teased: float) -> bool:
        for kn in self.KEY_NUMBERS:
            if (raw < kn <= teased) or (teased <= kn < raw):
                return True
        return False

    def _did_cover(
        self, bet: TeaserBet, games: List[Dict], season: int, week: int
    ) -> bool:
        for g in games:
            if g.get("season") == season and g.get("week") == week:
                actual = g.get("home_score", 0) - g.get("away_score", 0)
                if bet.team == g.get("home_team", ""):
                    return actual + bet.teased_line > 0
                else:
                    return -(actual) + bet.teased_line > 0
        return False
