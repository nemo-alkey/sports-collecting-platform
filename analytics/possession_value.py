"""
analytics/possession_value.py — Possession Value & Tactical Analysis.

Implements two analytical tools for evaluating team and player performance
through the lens of chance quality:

1. **Possession Value (PV) calculator**
   Uses a Markov-chain zone model: the pitch is divided into 12×8 grid cells,
   each with a pre-assigned goal probability derived from historical data.
   Every completed pass moves the ball between zones — the PV added by a
   player is the net change in goal probability across all their passes.
   Results are stored in a ``player_pv`` SQLite table.

2. **Sterile possession detector**
   Identifies teams with high average possession (>60%) but a below-average
   shots-per-pass ratio.  These teams dominate the ball without creating
   quality chances — prime candidates for upset by counter-attacking
   underdogs, especially in away games.

References
----------
* Fernandez, J., & Bornn, L. (2018).  Wide Open Spaces: A statistical
  technique for measuring space creation in professional soccer.
* Spearman, W. (2018).  Beyond Expected Goals.  MIT Sloan Sports Analytics.

Usage
-----
    python analytics/possession_value.py
"""

from __future__ import annotations

import csv
import math
import os
import random
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

# ===================================================================
# Markov-chain zone model
# ===================================================================

# Pitch dimensions (normalized 0–100)
FIELD_WIDTH: int = 100
FIELD_HEIGHT: int = 100

# Zone grid: 12 columns × 8 rows = 96 zones
ZONE_COLS: int = 12
ZONE_ROWS: int = 8
ZONE_WIDTH: float = FIELD_WIDTH / ZONE_COLS   # ~8.33
ZONE_HEIGHT: float = FIELD_HEIGHT / ZONE_ROWS  # ~12.5

# Pre-assigned goal probabilities per zone (x, y) column index.
# Higher near the opponent's goal (right side, x → high), central
# strips have higher conversion than wide areas.
# Values calibrated to ~1.1 total goals per match for the attacking team.
def _build_zone_goal_probs() -> Dict[Tuple[int, int], float]:
    """Return a dict mapping (col, row) → base goal probability.

    The probability increases exponentially with proximity to the opponent's
    goal (higher column index) and is highest in central channels (rows 3-4).
    """
    probs: Dict[Tuple[int, int], float] = {}
    for col in range(ZONE_COLS):
        # Distance factor: zones closer to goal (higher col) have higher prob
        dist_factor = math.exp(0.25 * (col - ZONE_COLS))  # ~0.05 at col=0 → ~1.0 at col=11

        for row in range(ZONE_ROWS):
            # Centrality factor: centre rows (3,4) get a bonus
            centrality = 1.0 - 0.5 * abs(row - 3.5) / 3.5  # 1.0 at centre, ~0.5 at edges

            # Base probability scaled so the sum across all realistic zones
            # yields ~1.1 goals per match per team
            base = 0.0003 * dist_factor * centrality
            probs[(col, row)] = round(base, 8)
    return probs


ZONE_GOAL_PROBS = _build_zone_goal_probs()


def zone_for_position(x: float, y: float) -> Tuple[int, int]:
    """Return the (col, row) zone index for a position (0–100, 0–100)."""
    col = min(int(x / ZONE_WIDTH), ZONE_COLS - 1)
    row = min(int(y / ZONE_HEIGHT), ZONE_ROWS - 1)
    return (col, row)


def goal_probability(col: int, row: int) -> float:
    """Return the base goal probability for a zone."""
    return ZONE_GOAL_PROBS.get((col, row), 0.0)


# ===================================================================
# Data models
# ===================================================================


@dataclass
class PlayerPV:
    """One player's Possession Value summary."""
    player: str
    team: str
    passes_attempted: int = 0
    passes_completed: int = 0
    total_pv_added: float = 0.0      # sum of (end_zone_prob - start_zone_prob)
    pv_per_pass: float = 0.0         # efficiency
    pass_completion_pct: float = 0.0


@dataclass
class SterileTeam:
    """A team flagged for sterile possession."""
    team: str
    avg_possession_pct: float
    shots_per_pass: float
    league_avg_shots_per_pass: float
    recent_results: List[str] = field(default_factory=list)
    upset_risk: str = ""             # HIGH / MEDIUM / LOW


# ===================================================================
# TASK 7: Possession Value calculator
# ===================================================================


def generate_pass_data(n_passes: int = 500) -> pd.DataFrame:
    """Generate a synthetic DataFrame of pass events for a single match.

    Columns
    -------
    player, team, start_x, start_y, end_x, end_y, outcome
    """
    random.seed(77)

    teams = ["Melbourne Storm", "Brisbane Broncos"]
    storm_players = ["Munster", "Hughes", "Grant", "Papenhuyzen", "Coates",
                     "Warbrick", "Asofa-Solomona", "Katoa", "Loiero", "Welch",
                     "King", "NAS", "Meaney"]
    broncos_players = ["Reynolds", "Mam", "Walsh", "Staggs", "Cobbo",
                       "Arthars", "Haas", "Carrigan", "Riki", "Piakura",
                       "Walters", "Jensen", "Smoothy"]

    records: List[Dict[str, Any]] = []

    for i in range(n_passes):
        # Alternate teams roughly 50/50
        if random.random() < 0.52:
            team = teams[0]
            player = random.choice(storm_players)
            # Storm attacking right → x tends higher
            sx = random.triangular(10, 90, 45)
            sy = random.triangular(5, 95, 50)
            # Pass direction: mostly forward (positive dx), some lateral/back
            dx = random.triangular(-15, 35, 12)
            dy = random.triangular(-25, 25, 0)
        else:
            team = teams[1]
            player = random.choice(broncos_players)
            sx = random.triangular(10, 90, 55)
            sy = random.triangular(5, 95, 50)
            dx = random.triangular(-35, 15, -12)
            dy = random.triangular(-25, 25, 0)

        ex = max(0, min(100, sx + dx))
        ey = max(0, min(100, sy + dy))

        # Outcome: completed vs incomplete
        # Shorter passes are more likely to complete
        pass_dist = math.sqrt(dx**2 + dy**2)
        complete_prob = max(0.4, 1.0 - pass_dist / 120)
        outcome = "complete" if random.random() < complete_prob else "incomplete"

        records.append({
            "player": player,
            "team": team,
            "start_x": round(sx, 1),
            "start_y": round(sy, 1),
            "end_x": round(ex, 1),
            "end_y": round(ey, 1),
            "outcome": outcome,
        })

    return pd.DataFrame(records)


def calculate_possession_value(df: pd.DataFrame) -> List[PlayerPV]:
    """Compute Possession Value added per player from a pass DataFrame.

    Only completed passes contribute to PV.  PV added = goal_prob(end_zone)
    − goal_prob(start_zone).  Negative values mean the player moved the ball
    away from goal (back-pass, lateral under pressure).

    Parameters
    ----------
    df:
        Must have columns: player, team, start_x, start_y, end_x, end_y, outcome.

    Returns
    -------
    List of ``PlayerPV``, one per player, sorted by total_pv_added descending.
    """
    player_stats: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
        "team": "",
        "attempted": 0,
        "completed": 0,
        "pv_sum": 0.0,
    })

    for _, row in df.iterrows():
        player = row["player"]
        team = row.get("team", "Unknown")
        stats = player_stats[player]
        stats["team"] = team
        stats["attempted"] += 1

        if row["outcome"] != "complete":
            continue

        stats["completed"] += 1

        # Zone calculations
        start_zone = zone_for_position(row["start_x"], row["start_y"])
        end_zone = zone_for_position(row["end_x"], row["end_y"])

        start_gp = goal_probability(*start_zone)
        end_gp = goal_probability(*end_zone)

        # PV added: change in goal probability
        pv_added = end_gp - start_gp
        stats["pv_sum"] += pv_added

    # Build result objects
    results: List[PlayerPV] = []
    for player, s in player_stats.items():
        att = s["attempted"]
        comp = s["completed"]
        results.append(PlayerPV(
            player=player,
            team=s["team"],
            passes_attempted=att,
            passes_completed=comp,
            total_pv_added=round(s["pv_sum"], 6),
            pv_per_pass=round(s["pv_sum"] / att, 6) if att > 0 else 0.0,
            pass_completion_pct=round(comp / att * 100, 1) if att > 0 else 0.0,
        ))

    results.sort(key=lambda x: -x.total_pv_added)
    return results


def store_player_pv(results: List[PlayerPV], db_path: str = "data/player_pv.db") -> None:
    """Create (or replace) the ``player_pv`` table and insert PV results."""
    os.makedirs(os.path.dirname(db_path) if os.path.dirname(db_path) else ".", exist_ok=True)
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS player_pv (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id TEXT DEFAULT 'match_001',
            player TEXT NOT NULL,
            team TEXT NOT NULL,
            passes_attempted INTEGER DEFAULT 0,
            passes_completed INTEGER DEFAULT 0,
            total_pv_added REAL DEFAULT 0.0,
            pv_per_pass REAL DEFAULT 0.0,
            pass_completion_pct REAL DEFAULT 0.0,
            calculated_at TEXT DEFAULT (datetime('now'))
        )
    """)

    # Clear previous match data
    cursor.execute("DELETE FROM player_pv WHERE match_id = 'match_001'")

    for r in results:
        cursor.execute("""
            INSERT INTO player_pv
                (player, team, passes_attempted, passes_completed,
                 total_pv_added, pv_per_pass, pass_completion_pct)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (r.player, r.team, r.passes_attempted, r.passes_completed,
              r.total_pv_added, r.pv_per_pass, r.pass_completion_pct))

    conn.commit()
    conn.close()
    print(f"  Stored {len(results)} player PV records → {db_path}")


# ===================================================================
# TASK 8: Sterile possession detector
# ===================================================================


def generate_team_possession_data() -> pd.DataFrame:
    """Return a synthetic DataFrame of team-level possession and shot metrics
    for one round of NRL matches."""
    teams_data = [
        # Team                 Poss%  Passes  Shots  Recent results
        ("Melbourne Storm",     62.5,   320,    18,   ["W 26-12", "W 34-8", "W 18-16"]),
        ("Penrith Panthers",    48.3,   280,    22,   ["W 22-10", "L 14-18", "W 30-6"]),
        ("Brisbane Broncos",    54.1,   290,    15,   ["L 12-20", "W 24-18", "L 8-14"]),
        ("Sydney Roosters",     68.2,   350,    11,   ["W 16-14", "L 10-22", "W 20-18"]),
        ("South Sydney",        45.7,   260,    19,   ["L 6-30", "W 28-10", "W 24-12"]),
        ("Parramatta Eels",     64.8,   340,    13,   ["L 14-16", "L 12-20", "W 18-12"]),
        ("Cronulla Sharks",     51.0,   270,    16,   ["W 20-8", "W 16-12", "L 10-18"]),
        ("Canberra Raiders",    71.5,   370,    10,   ["W 14-12", "L 8-16", "L 12-14"]),
        ("North Queensland",    42.3,   250,    17,   ["W 30-10", "W 24-16", "L 12-18"]),
        ("Newcastle Knights",   56.0,   300,    14,   ["L 18-20", "L 10-24", "W 16-8"]),
        ("Canterbury Bulldogs", 67.9,   360,    12,   ["L 8-16", "L 10-18", "L 6-22"]),
        ("Wests Tigers",        39.1,   230,    14,   ["L 4-36", "L 10-28", "L 12-20"]),
    ]

    return pd.DataFrame(teams_data, columns=[
        "team", "possession_pct", "passes", "shots", "recent_results",
    ])


def detect_sterile_possession(df: pd.DataFrame) -> List[SterileTeam]:
    """Identify teams whose possession doesn't translate into shots.

    A team is "sterile" if:
    - possession_pct > 60
    - shots_per_pass < league_avg_shots_per_pass

    Parameters
    ----------
    df:
        Must have columns: team, possession_pct, passes, shots, recent_results.

    Returns
    -------
    List of ``SterileTeam``, ranked by how extreme the possession-inefficiency
    gap is.
    """
    if df.empty:
        return []

    # League baseline
    league_avg_shots_per_pass = df["shots"].sum() / df["passes"].sum() if df["passes"].sum() > 0 else 0.05

    sterile: List[SterileTeam] = []

    for _, row in df.iterrows():
        team = row["team"]
        poss = row["possession_pct"]
        passes = int(row["passes"])
        shots = int(row["shots"])
        recent = row.get("recent_results", [])
        if isinstance(recent, str):
            recent = eval(recent) if recent.startswith("[") else []

        spp = shots / passes if passes > 0 else 0.0  # shots per pass

        if poss <= 60.0:
            continue
        if spp >= league_avg_shots_per_pass:
            continue

        # Upset risk: higher possession + lower efficiency = more vulnerable
        # on the road against counter-attacking teams
        gap = (poss - 60.0) / 10.0 + (league_avg_shots_per_pass - spp) * 100
        if gap > 1.5:
            risk = "HIGH"
        elif gap > 0.8:
            risk = "MEDIUM"
        else:
            risk = "LOW"

        sterile.append(SterileTeam(
            team=team,
            avg_possession_pct=round(poss, 1),
            shots_per_pass=round(spp, 4),
            league_avg_shots_per_pass=round(league_avg_shots_per_pass, 4),
            recent_results=recent,
            upset_risk=risk,
        ))

    sterile.sort(key=lambda s: -s.avg_possession_pct)
    return sterile


# ===================================================================
# Main CLI
# ===================================================================


def print_section_header(title: str) -> None:
    print(f"\n{'='*70}")
    print(f"  {title}")
    print(f"{'='*70}")


def main() -> None:
    # ------------------------------------------------------------------
    # TASK 7: Possession Value calculator
    # ------------------------------------------------------------------
    print_section_header("TASK 7: POSSESSION VALUE (PV) CALCULATOR")

    # Generate pass data
    print("  Generating 500 synthetic pass events …")
    df_passes = generate_pass_data(n_passes=500)

    # Quick stats
    completed = (df_passes["outcome"] == "complete").sum()
    print(f"  Passes: {len(df_passes)} total, {completed} completed "
          f"({completed/len(df_passes)*100:.1f}%)")

    # Calculate PV
    pv_results = calculate_possession_value(df_passes)

    # Display top and bottom players
    print(f"\n  Possession Value Added (PV):")
    print(f"  {'Player':22s} {'Team':20s} {'Att':>4s} {'Cmp%':>6s} "
          f"{'PV+':>10s} {'PV/pass':>8s}")
    print(f"  {'-'*22} {'-'*20} {'-'*4} {'-'*6} {'-'*10} {'-'*8}")

    for p in pv_results[:8]:
        print(
            f"  {p.player:22s} {p.team:20s} {p.passes_attempted:>4d} "
            f"{p.pass_completion_pct:>5.1f}% {p.total_pv_added:>+10.6f} "
            f"{p.pv_per_pass:>+8.6f}"
        )
    if len(pv_results) > 8:
        print(f"  … ({len(pv_results) - 8} more players)")

    # Bottom performers
    print(f"\n  Lowest PV contributors:")
    print(f"  {'Player':22s} {'Team':20s} {'Att':>4s} {'Cmp%':>6s} "
          f"{'PV+':>10s} {'PV/pass':>8s}")
    print(f"  {'-'*22} {'-'*20} {'-'*4} {'-'*6} {'-'*10} {'-'*8}")
    for p in pv_results[-5:]:
        print(
            f"  {p.player:22s} {p.team:20s} {p.passes_attempted:>4d} "
            f"{p.pass_completion_pct:>5.1f}% {p.total_pv_added:>+10.6f} "
            f"{p.pv_per_pass:>+8.6f}"
        )

    # Store in database
    store_player_pv(pv_results)

    # ------------------------------------------------------------------
    # TASK 8: Sterile possession detector
    # ------------------------------------------------------------------
    print_section_header("TASK 8: STERILE POSSESSION DETECTOR")

    df_teams = generate_team_possession_data()
    league_spp = df_teams["shots"].sum() / df_teams["passes"].sum()
    print(f"  League avg shots-per-pass: {league_spp:.4f}")
    print(f"  Threshold: possession > 60% AND shots-per-pass < league avg")

    sterile = detect_sterile_possession(df_teams)

    if sterile:
        print(f"\n  {'Team':22s} {'Poss%':>6s} {'S/P':>7s} "
              f"{'Risk':>7s}  Recent Results")
        print(f"  {'-'*22} {'-'*6} {'-'*7} {'-'*7}  {'-'*30}")
        for s in sterile:
            results_str = ", ".join(s.recent_results)
            risk_tag = f"⚠ {s.upset_risk}"
            print(
                f"  {s.team:22s} {s.avg_possession_pct:>5.1f}% "
                f"{s.shots_per_pass:>7.4f} {risk_tag:>7s}  {results_str}"
            )

        # Contextual analysis
        print(f"\n  ANALYSIS:")
        print(f"  These teams hold the ball but don't create quality chances.")
        print(f"  They are vulnerable to counter-attacking underdogs, especially away:")
        for s in sterile:
            if s.upset_risk == "HIGH":
                print(f"\n    🔴 {s.team} ({s.avg_possession_pct:.0f}% poss, "
                      f"{s.shots_per_pass:.4f} S/P):")
                print(f"       HIGH upset risk in next away game.  Recent form: "
                      f"{', '.join(s.recent_results)}")
                print(f"       Recommendation: FADE {s.team} against counter-"
                      f"attacking opponents on the road.")
                print(f"       Look for underdog + line or underdog ML if the "
                      f"opponent has a positive xG delta.")
            elif s.upset_risk == "MEDIUM":
                print(f"\n    🟡 {s.team} ({s.avg_possession_pct:.0f}% poss):")
                print(f"       MEDIUM upset risk.  Monitor for line movement "
                      f"toward the underdog in the 24h before kickoff.")
    else:
        print(f"\n  No sterile possession teams detected — all high-possession "
              f"teams are converting at or above the league average rate.")

    print()


if __name__ == "__main__":
    main()
