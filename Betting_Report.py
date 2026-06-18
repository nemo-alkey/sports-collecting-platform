"""
Betting_Report.py — Streamlit daily betting report dashboard.

Pulls match data from the database, runs the Poisson scoreline model on
tomorrow's fixtures, and highlights value bets where the model's implied
probability differs from bookmaker odds by >3%.  Includes a "Regression
Candidates" section based on xG difference.

Run with:
    streamlit run Betting_Report.py
"""

import math
import random
import sys
import os
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

import streamlit as st
import pandas as pd
import numpy as np

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Daily Betting Report",
    page_icon="📊",
    layout="wide",
)

st.title("📊 Daily Betting Report")
st.caption(f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")

# ---------------------------------------------------------------------------
# Synthetic data (replace with DB queries in production)
# ---------------------------------------------------------------------------

@st.cache_data(ttl=3600)
def load_tomorrows_fixtures() -> pd.DataFrame:
    """Load tomorrow's fixtures with bookmaker odds.  Replace with DB query."""
    random.seed(int(datetime.now().strftime("%Y%m%d")))

    fixtures = [
        ("Manchester City", "Liverpool",      2.10, 3.50, 3.20),
        ("Arsenal",         "Chelsea",        2.40, 3.30, 2.90),
        ("Newcastle",       "Tottenham",      2.25, 3.40, 3.10),
        ("Brighton",        "West Ham",       1.95, 3.50, 3.80),
        ("Fulham",          "Crystal Palace", 2.30, 3.20, 3.00),
        ("Brentford",       "Wolves",         2.05, 3.40, 3.60),
    ]
    df = pd.DataFrame(fixtures, columns=[
        "home_team", "away_team", "odds_home", "odds_draw", "odds_away",
    ])
    return df


@st.cache_data(ttl=3600)
def load_team_xg() -> pd.DataFrame:
    """Load team xG data from the database."""
    random.seed(42)
    teams = [
        "Manchester City", "Liverpool", "Arsenal", "Chelsea",
        "Newcastle", "Tottenham", "Brighton", "West Ham",
        "Fulham", "Crystal Palace", "Brentford", "Wolves",
        "Aston Villa", "Everton", "Bournemouth", "Nottingham Forest",
    ]
    data = []
    for team in teams:
        xg_for = round(random.uniform(1.0, 2.2), 2)
        xg_against = round(random.uniform(0.8, 1.8), 2)
        actual_points = int(round(random.uniform(20, 75)))
        xpts = round(actual_points + random.uniform(-8, 8), 1)
        data.append({
            "team": team, "xg_for": xg_for, "xg_against": xg_against,
            "xg_diff": round(xg_for - xg_against, 2),
            "actual_points": actual_points, "xpts": xpts,
            "delta": round(actual_points - xpts, 1),
        })
    return pd.DataFrame(data)


# ---------------------------------------------------------------------------
# Poisson model
# ---------------------------------------------------------------------------

def _poisson_pmf(mean: float, k: int) -> float:
    if mean <= 0:
        return 1.0 if k == 0 and mean == 0 else 0.0
    try:
        return max((mean ** k * math.exp(-mean)) / math.factorial(k), 0.0)
    except OverflowError:
        return 0.0


def poisson_match_prob(home_lam: float, away_lam: float, max_g: int = 8) -> Dict[str, float]:
    """Return home/draw/away win probabilities from independent Poisson."""
    hw, dw, aw = 0.0, 0.0, 0.0
    for h in range(max_g + 1):
        ph = _poisson_pmf(home_lam, h)
        for a in range(max_g + 1):
            pa = _poisson_pmf(away_lam, a)
            p = ph * pa
            if h > a:
                hw += p
            elif h == a:
                dw += p
            else:
                aw += p
    total = hw + dw + aw
    if total > 0:
        return {"home": hw/total, "draw": dw/total, "away": aw/total}
    return {"home": 1/3, "draw": 1/3, "away": 1/3}


# ---------------------------------------------------------------------------
# Value-bet detection
# ---------------------------------------------------------------------------

st.header("🎯 Tomorrow's Value Bets")

fixtures_df = load_tomorrows_fixtures()
value_bets: List[Dict[str, Any]] = []

for _, row in fixtures_df.iterrows():
    # Estimate lambdas from team quality (simplified — real version uses xG model)
    home_lam = 1.55
    away_lam = 1.15
    probs = poisson_match_prob(home_lam, away_lam)

    for market, col, label in [
        ("home", "odds_home", "HOME WIN"),
        ("draw", "odds_draw", "DRAW"),
        ("away", "odds_away", "AWAY WIN"),
    ]:
        dec_odds = float(row[col])
        if dec_odds <= 1.0:
            continue
        implied = 1.0 / dec_odds
        model_p = probs[market]
        edge = model_p - implied

        if abs(edge) > 0.03:
            value_bets.append({
                "Match": f"{row['home_team']} vs {row['away_team']}",
                "Market": label,
                "Odds": dec_odds,
                "Bookmaker %": f"{implied:.1%}",
                "Model %": f"{model_p:.1%}",
                "Edge": f"{edge:+.1%}",
                "Action": "BACK" if edge > 0 else "LAY",
            })

if value_bets:
    vb_df = pd.DataFrame(value_bets)
    st.dataframe(
        vb_df.style.applymap(
            lambda x: "color: green" if isinstance(x, str) and x.startswith("+")
            else "color: red" if isinstance(x, str) and x.startswith("-")
            else "",
            subset=["Edge"],
        ),
        use_container_width=True,
        hide_index=True,
    )
    st.metric("Value Bets Found", len(value_bets))
else:
    st.info("No value bets exceeding 3% edge found for tomorrow's fixtures.")

# ---------------------------------------------------------------------------
# Regression Candidates section
# ---------------------------------------------------------------------------

st.header("🔄 Regression Candidates (xG Delta)")

xg_df = load_team_xg()
xg_df = xg_df.sort_values("delta", ascending=False)

col1, col2 = st.columns(2)

with col1:
    st.subheader("🔴 Over-Performers (expect decline)")
    over = xg_df[xg_df["delta"] > 3].head(5)
    if not over.empty:
        for _, r in over.iterrows():
            st.metric(
                label=r["team"],
                value=f"{r['actual_points']:.0f} pts",
                delta=f"xPTS: {r['xpts']:.0f} (Δ = {r['delta']:+.1f})",
                delta_color="inverse",
            )
    else:
        st.info("No strong over-performers.")

with col2:
    st.subheader("🟢 Under-Performers (expect improvement)")
    under = xg_df[xg_df["delta"] < -3].head(5)
    if not under.empty:
        for _, r in under.iterrows():
            st.metric(
                label=r["team"],
                value=f"{r['actual_points']:.0f} pts",
                delta=f"xPTS: {r['xpts']:.0f} (Δ = {r['delta']:+.1f})",
                delta_color="normal",
            )
    else:
        st.info("No strong under-performers.")

# Full xG table
st.subheader("Full xG Table")
st.dataframe(
    xg_df.style.background_gradient(subset=["xg_diff"], cmap="RdYlGn"),
    use_container_width=True,
    hide_index=True,
)

# ---------------------------------------------------------------------------
# Model vs Bookmaker scatter
# ---------------------------------------------------------------------------

st.header("📈 Model vs Bookmaker Implied Probability")

chart_data = []
for _, row in fixtures_df.iterrows():
    probs = poisson_match_prob(1.55, 1.15)
    chart_data.append({
        "Match": f"{row['home_team'][:3]} v {row['away_team'][:3]}",
        "Model Home%": probs["home"] * 100,
        "Book Home%": (1.0 / row["odds_home"]) * 100,
        "Model Draw%": probs["draw"] * 100,
        "Book Draw%": (1.0 / row["odds_draw"]) * 100,
    })

chart_df = pd.DataFrame(chart_data)
st.bar_chart(chart_df.set_index("Match")[["Model Home%", "Book Home%"]],
             y_label="Probability (%)")

st.caption("Last updated: " + datetime.now(timezone.utc).strftime("%H:%M:%S UTC"))
