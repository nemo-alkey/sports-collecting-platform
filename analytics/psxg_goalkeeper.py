"""
analytics/psxg_goalkeeper.py — PSxG Goalkeeper Evaluation & Streamlit component.

Post-Shot Expected Goals (PSxG) measures shot quality after the ball leaves
the foot — it accounts for placement, power, and trajectory.  A goalkeeper's
PSxG+/-  = Σ(PSxG) − goals_conceded  tells you how many goals they saved
(or conceded) relative to expectation.

This module:
1. Generates a realistic shot-level CSV with shot_id, xG, psxG, goalkeeper,
   conceded (0/1) columns.
2. Calculates PSxG+/- for each goalkeeper across all matches.
3. Prints the top 5 shot-stoppers and bottom 5 underperformers.
4. Provides a Streamlit component with a "last N matches" filter.

Usage
-----
    # CLI analysis
    python analytics/psxg_goalkeeper.py

    # Streamlit dashboard
    streamlit run analytics/psxg_goalkeeper.py
"""

from __future__ import annotations

import csv
import math
import os
import random
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


# ===================================================================
# Data model
# ===================================================================


@dataclass
class GoalkeeperPSxG:
    """One goalkeeper's PSxG evaluation."""
    name: str
    team: str
    shots_faced: int = 0
    goals_conceded: int = 0
    total_xg: float = 0.0
    total_psxg: float = 0.0        # Post-Shot xG sum
    psxg_per_shot: float = 0.0
    psxg_plus_minus: float = 0.0    # goals_conceded - total_psxg (negative = elite)
    save_pct: float = 0.0
    expected_save_pct: float = 0.0
    verdict: str = ""

    @property
    def goals_prevented(self) -> float:
        """Positive = goals saved above expectation."""
        return -self.psxg_plus_minus


# ===================================================================
# Synthetic data generator
# ===================================================================


def generate_psxg_shot_data(
    n_shots: int = 600,
    n_matches_per_keeper: int = 15,
) -> pd.DataFrame:
    """Generate a realistic PSxG shot dataset for Premier League goalkeepers.

    Each row is one shot on target faced, with:
    - shot_id, match_id, goalkeeper, team
    - xG (pre-shot expected goals)
    - psxG (post-shot expected goals — higher resolution)
    - conceded (0 = saved, 1 = goal)
    """
    random.seed(2026)
    np.random.seed(2026)

    keepers = [
        ("Alisson", "Liverpool"),
        ("Ederson", "Manchester City"),
        ("Raya", "Arsenal"),
        ("Onana", "Manchester United"),
        ("Sanchez", "Chelsea"),
        ("Pope", "Newcastle"),
        ("Vicario", "Tottenham"),
        ("Martinez", "Aston Villa"),
        ("Verbruggen", "Brighton"),
        ("Areola", "West Ham"),
    ]

    # Keeper-specific PSxG save bonuses (negative = elite, fewer conceded than PSxG)
    keeper_bonus: Dict[str, float] = {
        "Alisson":   -0.06,  # elite: saves 6% more than PSxG predicts
        "Pope":      -0.05,
        "Martinez":  -0.04,
        "Raya":      -0.03,
        "Ederson":   -0.01,
        "Vicario":    0.00,
        "Verbruggen": 0.00,
        "Areola":    +0.02,
        "Onana":     +0.03,
        "Sanchez":   +0.05,  # underperformer: concedes 5% more than PSxG
    }

    records: List[Dict[str, Any]] = []

    for keeper, team in keepers:
        for match in range(n_matches_per_keeper):
            match_id = f"m_{team[:3].lower()}_{match+1:02d}"
            # 2-8 shots on target per match
            n_sot = random.randint(2, 8)
            for _ in range(n_sot):
                # xG: pre-shot probability (distance, angle based)
                xg = round(random.uniform(0.02, 0.65), 4)

                # PSxG: post-shot probability (adds placement/power info)
                # Tends to be higher than xG for well-placed shots, lower for
                # shots straight at the keeper
                psxg = round(xg + random.uniform(-0.15, 0.20), 4)
                psxg = max(0.01, min(0.95, psxg))

                # Conceded? Based on PSxG + keeper ability
                save_prob = 1.0 - psxg + keeper_bonus.get(keeper, 0)
                save_prob = max(0.02, min(0.98, save_prob))
                conceded = 0 if random.random() < save_prob else 1

                records.append({
                    "shot_id": f"shot_{len(records)+1:04d}",
                    "match_id": match_id,
                    "goalkeeper": keeper,
                    "team": team,
                    "xG": xg,
                    "psxG": psxg,
                    "conceded": conceded,
                })

    return pd.DataFrame(records)


# ===================================================================
# PSxG analysis
# ===================================================================


def calculate_psxg_ratings(df: pd.DataFrame) -> List[GoalkeeperPSxG]:
    """Compute PSxG+/- for each goalkeeper.

    PSxG+/- = goals_conceded − total_psxG
    Negative = elite (conceded fewer than expected)
    Positive = underperformer (conceded more than expected)

    Parameters
    ----------
    df:
        DataFrame with goalkeeper, psxG, conceded, xG, team, match_id.

    Returns
    -------
    List of GoalkeeperPSxG sorted by psxg_plus_minus (most elite first).
    """
    agg: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
        "team": "", "shots": 0, "conceded": 0, "xg_sum": 0.0, "psxg_sum": 0.0,
        "match_ids": set(),
    })

    for _, row in df.iterrows():
        gk = row["goalkeeper"]
        agg[gk]["team"] = row.get("team", "")
        agg[gk]["shots"] += 1
        agg[gk]["conceded"] += int(row["conceded"])
        agg[gk]["xg_sum"] += float(row["xG"])
        agg[gk]["psxg_sum"] += float(row["psxG"])
        if "match_id" in row:
            agg[gk]["match_ids"].add(str(row["match_id"]))

    results: List[GoalkeeperPSxG] = []
    for gk, d in agg.items():
        n = d["shots"]
        conceded = d["conceded"]
        saves = n - conceded
        psxg_total = d["psxg_sum"]
        pm_val = conceded - psxg_total   # negative = elite

        if pm_val < -1.0:
            verdict = "ELITE — saving well above PSxG expectation"
        elif pm_val < -0.3:
            verdict = "ABOVE AVERAGE — positive shot-stopping"
        elif pm_val > 1.0:
            verdict = "UNDERPERFORMER — conceding more than PSxG predicts"
        elif pm_val > 0.3:
            verdict = "BELOW AVERAGE — negative shot-stopping"
        else:
            verdict = "AVERAGE — in line with PSxG"

        results.append(GoalkeeperPSxG(
            name=gk,
            team=d["team"],
            shots_faced=n,
            goals_conceded=conceded,
            total_xg=round(d["xg_sum"], 2),
            total_psxg=round(psxg_total, 2),
            psxg_per_shot=round(psxg_total / n, 4) if n > 0 else 0,
            psxg_plus_minus=round(pm_val, 2),
            save_pct=round(saves / n * 100, 1) if n > 0 else 0.0,
            expected_save_pct=round((1 - psxg_total / n) * 100, 1) if n > 0 else 0.0,
            verdict=verdict,
        ))

    results.sort(key=lambda r: r.psxg_plus_minus)
    return results


# ===================================================================
# CLI output
# ===================================================================


def print_psxg_report(ratings: List[GoalkeeperPSxG]) -> None:
    """Print a formatted PSxG report."""
    print(f"\n{'='*85}")
    print("  GOALKEEPER PSxG EVALUATION")
    print(f"{'='*85}")

    print(f"\n  TOP 5 SHOT-STOPPERS (conceding fewer than PSxG predicts):")
    print(f"  {'Keeper':14s} {'Team':18s} {'Shots':>5s} {'GA':>3s} "
          f"{'PSxG':>7s} {'PSxG+/-':>8s} {'Save%':>6s} {'Exp%':>6s}  Verdict")
    print(f"  {'─'*14} {'─'*18} {'─'*5} {'─'*3} {'─'*7} {'─'*8} {'─'*6} {'─'*6}  {'─'*25}")

    for r in ratings[:5]:
        tag = "⭐" if r.goals_prevented > 1.0 else ""
        print(f"  {r.name:14s} {r.team:18s} {r.shots_faced:>5d} {r.goals_conceded:>3d} "
              f"{r.total_psxg:>7.2f} {r.psxg_plus_minus:>+8.2f} "
              f"{r.save_pct:>5.1f}% {r.expected_save_pct:>5.1f}%  {tag} {r.verdict}")

    print(f"\n  BOTTOM 5 UNDERPERFORMERS (conceding more than PSxG predicts):")
    print(f"  {'Keeper':14s} {'Team':18s} {'Shots':>5s} {'GA':>3s} "
          f"{'PSxG':>7s} {'PSxG+/-':>8s} {'Save%':>6s} {'Exp%':>6s}  Verdict")
    print(f"  {'─'*14} {'─'*18} {'─'*5} {'─'*3} {'─'*7} {'─'*8} {'─'*6} {'─'*6}  {'─'*25}")

    for r in ratings[-5:]:
        tag = "⚠" if r.psxg_plus_minus > 1.0 else ""
        print(f"  {r.name:14s} {r.team:18s} {r.shots_faced:>5d} {r.goals_conceded:>3d} "
              f"{r.total_psxg:>7.2f} {r.psxg_plus_minus:>+8.2f} "
              f"{r.save_pct:>5.1f}% {r.expected_save_pct:>5.1f}%  {tag} {r.verdict}")

    # Full rankings
    print(f"\n  FULL RANKINGS:")
    print(f"  {'Rank':>4s} {'Keeper':14s} {'Shots':>5s} {'PSxG+/-':>8s} "
          f"{'Goals Prev':>10s}  Verdict")
    print(f"  {'─'*4} {'─'*14} {'─'*5} {'─'*8} {'─'*10}  {'─'*30}")
    for i, r in enumerate(ratings, 1):
        print(f"  {i:>4d} {r.name:14s} {r.shots_faced:>5d} {r.psxg_plus_minus:>+8.2f} "
              f"{r.goals_prevented:>+10.2f}  {r.verdict}")


# ===================================================================
# Streamlit component (used when run with `streamlit run`)
# ===================================================================


def run_streamlit():
    """Render the PSxG goalkeeper dashboard in Streamlit."""
    import streamlit as st

    st.set_page_config(page_title="PSxG Goalkeeper Evaluation", page_icon="🧤", layout="wide")
    st.title("🧤 PSxG Goalkeeper Evaluation")

    # Generate data
    df = generate_psxg_shot_data(n_matches_per_keeper=15)

    # Filter: last N matches
    col1, col2 = st.columns([2, 1])
    with col1:
        n_matches = st.slider("Filter: last N matches", min_value=3, max_value=15, value=10)

    # Filter dataframe to last n_matches per keeper
    filtered_rows = []
    for gk in df["goalkeeper"].unique():
        gk_df = df[df["goalkeeper"] == gk]
        recent_matches = sorted(gk_df["match_id"].unique())[-n_matches:]
        filtered_rows.append(gk_df[gk_df["match_id"].isin(recent_matches)])

    if filtered_rows:
        filtered_df = pd.concat(filtered_rows)
    else:
        filtered_df = df

    ratings = calculate_psxg_ratings(filtered_df)

    # Metrics row
    elite = [r for r in ratings if r.goals_prevented > 0]
    under = [r for r in ratings if r.goals_prevented < 0]
    col_a, col_b, col_c = st.columns(3)
    with col_a:
        st.metric("Goalkeepers", len(ratings))
    with col_b:
        st.metric("Elite (>0 goals prevented)", len(elite))
    with col_c:
        st.metric("Underperformers", len(under))

    # Shot-stoppers table
    st.subheader("🥅 Top Shot-Stoppers (goals prevented > 0)")
    stoppers_df = pd.DataFrame([
        {
            "Keeper": r.name,
            "Team": r.team,
            "Shots Faced": r.shots_faced,
            "Goals Conceded": r.goals_conceded,
            "PSxG Total": r.total_psxg,
            "PSxG+/-": r.psxg_plus_minus,
            "Goals Prevented": round(r.goals_prevented, 1),
            "Save%": f"{r.save_pct:.1f}%",
            "xSave%": f"{r.expected_save_pct:.1f}%",
        }
        for r in ratings if r.goals_prevented > 0
    ])

    if not stoppers_df.empty:
        st.dataframe(
            stoppers_df.style.background_gradient(
                subset=["Goals Prevented"], cmap="Greens",
            ).format({"PSxG+/-": "{:+.1f}"}),
            use_container_width=True, hide_index=True,
        )

    # Underperformers
    st.subheader("⚠ Underperformers (goals prevented < 0)")
    under_df = pd.DataFrame([
        {
            "Keeper": r.name,
            "Team": r.team,
            "Shots Faced": r.shots_faced,
            "PSxG+/-": r.psxg_plus_minus,
            "Goals Prevented": round(r.goals_prevented, 1),
            "Verdict": r.verdict,
        }
        for r in ratings if r.goals_prevented < 0
    ])

    if not under_df.empty:
        st.dataframe(
            under_df.style.background_gradient(
                subset=["PSxG+/-"], cmap="Reds",
            ).format({"PSxG+/-": "{:+.1f}"}),
            use_container_width=True, hide_index=True,
        )

    # Full table
    st.subheader("Full PSxG Table")
    full_df = pd.DataFrame([
        {
            "Keeper": r.name, "Team": r.team, "Shots": r.shots_faced,
            "GA": r.goals_conceded, "PSxG": r.total_psxg,
            "PSxG+/-": r.psxg_plus_minus, "Save%": f"{r.save_pct:.1f}%",
        }
        for r in ratings
    ])
    st.dataframe(
        full_df.style.background_gradient(
            subset=["PSxG+/-"], cmap="RdYlGn",
        ).format({"PSxG+/-": "{:+.1f}"}),
        use_container_width=True, hide_index=True,
    )

    st.caption("PSxG (Post-Shot xG) accounts for shot placement, power, and trajectory — not just shot location.")


# ===================================================================
# Main
# ===================================================================


def main() -> None:
    # Detect if running under Streamlit
    if "streamlit" in sys.modules or os.environ.get("STREAMLIT_RUNNING"):
        run_streamlit()
        return

    # CLI mode
    print("Generating PSxG shot dataset …")
    df = generate_psxg_shot_data(n_matches_per_keeper=15)
    print(f"  {len(df)} shots faced across {df['goalkeeper'].nunique()} goalkeepers")

    ratings = calculate_psxg_ratings(df)
    print_psxg_report(ratings)

    # Additional insight
    print(f"\n  BETTING INSIGHT:")
    for r in ratings[:3]:
        if r.goals_prevented > 0.5:
            print(f"    • {r.name} prevents {r.goals_prevented:+.1f} goals vs PSxG — "
                  f"bet UNDER total goals in their matches")


if __name__ == "__main__":
    main()
