# Sports Collecting Platform — Instruction Manual & Strategic Analysis

**Generated:** 2026-06-17 | **Author:** CodeWhale Quantitative Analysis Team

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Platform Architecture](#2-platform-architecture)
3. [Complete Module Catalogue](#3-complete-module-catalogue)
4. [FIFA World Cup 2026 Suite — Deep Dive](#4-fifa-world-cup-2026-suite--deep-dive)
5. [Deployment & Operations Guide](#5-deployment--operations-guide)
6. [Data Flow & Integration Patterns](#6-data-flow--integration-patterns)
7. [Betting Mathematics Reference](#7-betting-mathematics-reference)
8. [Strategic Recommendations](#8-strategic-recommendations)
9. [Known Limitations & Roadmap](#9-known-limitations--roadmap)
10. [Appendix: File Reference](#10-appendix-file-reference)

---

## 1. Executive Summary

The **Sports Collecting Platform** is a production-grade, multi-sport data collection, odds aggregation, and professional betting analytics system. It was originally built around TAB NZ (New Zealand's Totalisator Agency Board) and the author's specific bet types — NRL winning margins, AFL first goal kicker — but has since expanded to cover **8 sports** across **8+ bookmakers**.

The platform operates across six architectural layers (Config → Core → Sports → Pipelines → Analytics → Scripts), enforces strict dependency isolation, and deploys via Docker Compose with PostgreSQL 16, Redis 7, Prometheus metrics, and a Grafana dashboard.

### Platform Stats

| Metric | Value |
|--------|-------|
| Python source files | 135+ (excluding venv) |
| Automated tests | 353 (20+ test files) |
| Analytical modules | 46 |
| Docker services | 5 (app, dashboard, PostgreSQL, Prometheus, Grafana) |
| World Cup suite lines | 1,248 (15 models) |
| Sports covered | NRL, AFL, NFL, MLB, UFC, FIFA World Cup, NASCAR, IndyCar |

The centrepiece of recent development is the **FIFA World Cup 2026 Quantitative Betting Suite** — a 1,248-line model library implementing Ian Graham's methodology with Dixon-Coles match prediction, 100,000 Monte Carlo tournament simulations, Bayesian team strength updating, and 8 distinct betting market models, exposed through a 6-tab Streamlit dashboard at `http://localhost:8501`.

---

## 2. Platform Architecture

### 2.1 Layer Model

The codebase enforces a strict six-layer dependency chain:

```
Config  ──>  Core  ──>  Sports  ──>  Pipelines  ──>  Analytics  ──>  Scripts
```

Each layer depends only on layers above it. The key invariant: **Core never imports from Sports or Pipelines.**

| Layer | Files | Role |
|-------|-------|------|
| **Config** | 14 YAML + 2 Python | Runtime settings, sport registries, venue data, secret templating |
| **Core** | 15 modules | ORM, HTTP client, math engine, scrapers, WebSocket feeds |
| **Sports** | 40 modules (8 sports) | Per-sport collectors, scrapers, models, stats |
| **Pipelines** | 8 modules | ETL scheduling, odds aggregation, quality checks, notifications |
| **Analytics** | 19 modules | xG, Poisson, Dixon-Coles, World Cup suite, backtesting |
| **Scripts** | 18 modules | CLI entry points, data acquisition, ETL, reporting |

### 2.2 Database Model

The PostgreSQL schema (SQLAlchemy ORM, `core/db_models.py`, 761 lines):

```
Sport → Competition → Event → Participant → Result
     → Market → Selection → Odds
Bookmaker → BetRecord → BankrollHistory → LineMovement
```

The World Cup extension adds four new tables under schema `fifa_worldcup`:

| Table | Columns |
|-------|---------|
| `worldcup_fixtures` | external_id, round, group_id, home_team, away_team, start_time, venue_name, status |
| `worldcup_groups` | group_id, team, group_rank |
| `worldcup_players` | player_name, team, position, age, club |
| `worldcup_rankings` | team, fifa_ranking, power_rating |

### 2.3 Test Breakdown

353 automated tests across 20+ files:

| Category | Count | Key files |
|----------|-------|-----------|
| Core utilities | 98 | Kelly, Poisson, Shin, arbitrage, odds |
| Sport collectors | 81 | UFC (43), AFL (23), NRL (15) |
| Pipelines | 12 | Scheduler, odds updater, notifications |
| Integration | 19 | End-to-end pipeline, stress, recovery |
| Live scraper | 18 | All sports, orchestrator |
| Analytics | 47 | SGM, Kelly, Excel, futures |
| Other | 78 | TAB NZ, final verification, backfill |

---

## 3. Complete Module Catalogue

### 3.1 Core Infrastructure

| File | Lines | Purpose |
|------|-------|---------|
| `core/utils.py` | 1,340 | Math engine: Kelly, Poisson, Shin, odds conversion, sports-card validation |
| `core/db_models.py` | 761 | SQLAlchemy ORM — 11 tables, 6 enums |
| `core/base_collector.py` | 1,171 | Abstract collector: retry, rate-limit, competition auto-creation |
| `core/websocket_manager.py` | 696 | Multi-provider feed manager, arb scanner, circuit breaker |
| `core/weather_collector.py` | 550 | OpenWeatherMap API, wind direction, track temperature |
| `core/advanced_odds_scraper.py` | 524 | Selenium + BeautifulSoup, anti-detection |
| `core/multi_bookmaker.py` | — | Multi-bookmaker aggregation, best-price logic |
| `core/tab_nz_scraper.py` | — | NZ TAB margin market scraper |
| `core/api_discovery.py` | — | Reverse-engineer hidden JSON APIs |
| `core/sgm_scraper.py` | — | Same-game multi offer scraping |
| `core/metrics.py` | — | Prometheus: scrape duration, odds updates, errors |

### 3.2 Sports Collectors

Each sport follows a standard structure: `collector.py`, `scraper.py`, `models.py`, `config.yaml`, optional `stats_collector.py`.

| Sport | Type | Key markets |
|-------|------|-------------|
| NRL | Rugby league | Winning margins, powerplays, SGMs |
| AFL | Australian rules | Winning margins, first goal kicker |
| NFL | American football | Spreads, totals, player props |
| MLB | Baseball | Strikeout props, bullpen fatigue (503-line collector) |
| UFC | MMA | Significant strikes, takedowns, method-of-victory |
| FIFA World Cup | Soccer | Correct score, goal scorer, tournament futures |
| NASCAR | Motorsport | Driver matchups, stage winners |
| IndyCar | Motorsport | Qualifying, race winner |

### 3.3 Pipelines

| Module | Lines | Purpose |
|--------|-------|---------|
| `etl_schedule.py` | 361 | Cron scheduler, DAG, alert engine, bankroll snapshots |
| `odds_updater.py` | — | Arbitrage detection (multi-leg, feasibility scoring), steam move detection |
| `data_quality.py` | 373 | Missing events, stale odds, duplicates, outliers, auto-heal |
| `notifications.py` | 530 | Email, SMS, push, Discord — priority queues, rate limiting, retry |
| `injury_monitor.py` | — | NLP injury classification for star players |
| `sentiment_scraper.py` | — | Public betting percentages, social sentiment |
| `prop_line_tracker.py` | — | Prop-bet line movement history |

### 3.4 Analytics Engine

| Module | Concept | Description |
|--------|---------|-------------|
| `xg_model.py` | xG | Logistic regression, player over-performance rankings |
| `xg_team_analysis.py` | xPTS | Expected points from xG, paper tiger detector |
| `poisson_scoreline.py` | Poisson | `poisson_match(home_lam, away_lam)`, market probs |
| `poisson_models.py` | PSxG | Goalkeeper save% + striker SoT prop models |
| `psxg_goalkeeper.py` | GK eval | Streamlit component for goalkeeper dashboard |
| `live_odds_app.py` | In-play | Strike-back debunker + live Asian Handicap |
| `home_advantage_referee.py` | Referee | Crowd-noise correlation + VAR penalty backtest |
| `transfer_squad_efficiency.py` | Transfers | Anna Karenina simulator + wage-bill efficiency |
| `possession_value.py` | PV | Markov-chain zone possession value calculator |
| `adaptive_kelly.py` | Kelly | Volatility-adjusted Kelly fraction manager |
| `backtester.py` | Backtest | 15 situational angles, Wong teasers, grid search |
| `dashboard.py` | Dashboard | 519-line Van Smith betting console |
| `excel_exporter.py` | Export | Formatted Excel workbook with charts |
| `portfolio_allocator.py` | Portfolio | Markowitz mean-variance across sports/strategies |
| `sgm_calculator.py` | SGM | Fair odds for correlated same-game multis |
| `model_trainer.py` | ML | XGBoost power ratings (23 features), A/B registry |
| `sentiment_analyzer.py` | NLP | Public-betting sentiment analysis |
| `worldcup_models.py` | World Cup | **1,248 lines — 15 models (see §4)** |

---

## 4. FIFA World Cup 2026 Suite — Deep Dive

The World Cup 2026 model suite (`analytics/worldcup_models.py`, 1,248 lines) is the most advanced betting model in the platform, implementing Ian Graham's methodology across 15 distinct models.

### 4.1 Bayesian Team Strength Priors (Model #1)

Blends three sources:
- **40%** historical World Cup xG difference per game (2010–2022)
- **40%** Elo rating (converted from FIFA rankings)
- **20%** neutral baseline (league average = 1.0)

Output: `TeamStrength(att, def_, fifa_rank, power_rating)` for all 48 teams.

### 4.2 Dixon-Coles for 3-Team Groups (Model #2)

Adapted for the 48-team, 16-group, 3-team-per-group format:

- **Conservative factor:** λ × 0.85 for group-stage matches
- **Penalty shootout tiebreaker:** Drawn matches award an extra point via simulated PKs
- **Host boost:** USA, Canada, Mexico receive +0.30 goals/game
- **Travel penalty:** West Coast teams incur up to 0.088 reduction in attack

Output: Per-group qualification probabilities, expected points, most likely order. Typical xPTS values: 2.4–3.5 per team.

### 4.3 Knockout Survival Model (Model #4)

100,000 Monte Carlo tournament simulations:

| Stage | Time | Rates |
|-------|------|-------|
| 90-minute | Normal | Dixon-Coles λ |
| Extra Time | +30 min | Both rates × 0.35 |
| Penalties | If still tied | 50/50 win probability |

Round-by-round statistics: ~30.7% extra time, ~17.2% penalties across all knockout rounds.

### 4.4 Betting Market Models (#8–#15)

| # | Model | Key insight |
|---|-------|-------------|
| 8 | **Over/Under** | Group λ × 0.85 → systematic LAY opportunities |
| 9 | **BTTS** | Goal-difference chasing factor for final group matches |
| 10 | **Correct Score** | 90-minute exact scorelines, BACK 0-0 (+3.7%) |
| 11 | **Golden Boot** | Player xG share × team tournament goals (Mbappé 28.6%) |
| 12 | **To Reach QFs** | 20k tournament sims → +23.5% edge for Italy |
| 13 | **Red Card In-Play** | +0.5 λ for 11v10, −0.3 for 10v11 |
| 14 | **Penalty Shootout** | P(90' draw) × 50% → fair odds |
| 15 | **Group Points Exact** | Full 0/1/2/3/4/6 points distribution |

### 4.5 Streamlit Dashboard

Six interactive tabs at `http://localhost:8501` → "World Cup 2026":

1. **Today's Matches** — Fixtures, model probs, value-bet highlights
2. **Group Standings** — Points, xG, xGA, P(Advance), xG bar charts
3. **Tournament Bracket** — R32 matchups, click-through advancement
4. **Player Stats** — xG leaderboard, over-performer flags (>20% = fade)
5. **Value Bets** — Filterable by edge (1–15%) and Kelly stake (0.1–2.0%)
6. **Model Calibration** — Brier score, reliability diagram, round accuracy

---

## 5. Deployment & Operations Guide

### 5.1 Prerequisites

- Docker Engine 24+ and Docker Compose v2
- 4 GB RAM minimum (8 GB recommended)
- 20 GB disk
- Python 3.10–3.12 (for local development)
- API keys (optional): The Odds API, OpenWeatherMap, football-data.org, Betfair, Telegram, Slack

### 5.2 Quick Start (Docker)

```bash
git clone <repo-url> sports-collecting-platform
cd sports-collecting-platform

# Set environment variables
export ODDS_API_KEY="your_key"
export OPENWEATHER_API_KEY="your_key"
export TELEGRAM_BOT_TOKEN="your_token"
export SLACK_WEBHOOK_URL="your_webhook"

# Build and start all services
docker compose --profile dashboard up -d

# Verify
docker compose ps
curl http://localhost:8501    # Streamlit dashboard
curl http://localhost:3000    # Grafana
curl http://localhost:9090    # Prometheus
```

### 5.3 Quick Start (Lightweight)

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python scripts/setup_db.py
streamlit run Betting_Report.py
```

### 5.4 Service Map

```
┌─────────────┐    ┌──────────────┐    ┌─────────────┐
│ PostgreSQL  │◄───│  App (ETL)   │───▶│   Redis     │
│   :5432     │    │  scheduler   │    │   :6379     │
└──────┬──────┘    └──────────────┘    └─────────────┘
       │
┌──────┴──────┐    ┌──────────────┐    ┌─────────────┐
│  Dashboard  │    │  Prometheus  │    │   Grafana   │
│  :8501      │    │  :9090       │    │   :3000     │
└─────────────┘    └──────────────┘    └─────────────┘
```

### 5.5 Scheduled Jobs

| Schedule | Job | Script |
|----------|-----|--------|
| Hourly | Fixture + odds → value-bet scan | `schedule_crawler.py` |
| Every 6 hours | World Cup live results ETL | `worldcup2026_data.py etl` |
| Daily | Data quality validation | `data_quality.py` |
| Weekly (Fri 8 AM ET) | PDF betting report | `weekly_report.py` |
| Per-matchday | Bayesian team strength update | Re-run models |

### 5.6 Environment Variables

| Variable | Purpose | Required? |
|----------|---------|-----------|
| `SPORTS_DATABASE_URL` | PostgreSQL connection | Yes (Docker) |
| `ODDS_API_KEY` | The Odds API v4 | Optional |
| `FOOTBALL_DATA_API_KEY` | football-data.org | Optional |
| `OPENWEATHER_API_KEY` | Weather data | Optional |
| `TELEGRAM_BOT_TOKEN` | Alert notifications | Optional |
| `SLACK_WEBHOOK_URL` | +EV bet alerts | Optional |
| `BETFAIR_APP_KEY` | Exchange integration | Optional |

---

## 6. Data Flow & Integration Patterns

### 6.1 Standard ETL Cycle

1. `etl_schedule.py` fires a cron trigger for sport X
2. Collector's `collect_schedule()` or `collect_odds()` is called
3. `scraper.py` fetches raw HTML/API/PDF data from bookmakers
4. `parse_response()` normalises into the platform's standard dict format
5. `store_event()` / `store_odds()` persists to PostgreSQL via SQLAlchemy
6. `odds_updater.py` aggregates multi-bookmaker odds, detects arbs + steam moves
7. `data_quality.py` validates freshness, outliers, duplicates
8. `notifications.py` sends alerts (Telegram, email, SMS, Discord)
9. Analytics modules consume the database for models, backtests, dashboards
10. Streamlit dashboard reads DB and renders live odds, value bets, bankroll

### 6.2 World Cup 2026 Data Pipeline

| Phase | Action | Command |
|-------|--------|---------|
| 1 (one-time) | Scrape schedule → squads → historical → rankings → power_ratings | `python scripts/worldcup2026_data.py scrape` |
| 2 (ongoing) | ETL every 6h → update scores → Bayesian update → re-run 100k sims | `python scripts/worldcup2026_data.py etl` |
| 3 (per-match) | Live in-play signals via birth-process model | `python dixon_robinson_live.py` |

### 6.3 Adding a New Sport

1. Create `sports/<sport>/` with `collector.py`, `scraper.py`, `models.py`, `config.yaml`
2. Register in `config/sports_config.yaml` under `sports: {code: ..., active: true}`
3. Add team/driver registry to `config.yaml`
4. Run `python scripts/setup_db.py`
5. Add to `etl_config.yaml` cron schedules

---

## 7. Betting Mathematics Reference

The platform implements professional betting mathematics as described in the literature (Wong, Levitt, Thorp, Buchdahl, Graham, Dixon & Coles).

### 7.1 Kelly Criterion

Location: `core/utils.py: kelly_criterion_full()`

- Fractional Kelly (default ¼)
- Simultaneous Kelly: divide by √n for multi-bet
- Adaptive Kelly: EMA-smoothed volatility adjustment (`analytics/adaptive_kelly.py`)
- 50% bankroll cap, 0.01% min stake, near-zero net-odds protection

### 7.2 Poisson Probability

Location: `core/utils.py: poisson_probability()`

- Log-space computation with Stirling's approximation for large k
- Applications: MLB strikeouts, NRL/AFL tries, FIFA goals, live birth process

### 7.3 Dixon-Coles Model

Location: `analytics/worldcup_models.py` (adapted for 3-team groups)

```
λ_home = attack_home × defence_away × home_advantage
λ_away = attack_away × defence_home
```

- τ (tau) correlation for low scores (ρ adjusts 0-0, 1-0, 0-1, 1-1)
- Neutral-venue variant with travel-distance penalty

### 7.4 Shin's Method

Location: `futures/future_markets.py: ShinProbabilityEstimator`

- Removes favourite-longshot bias by estimating insider-trading proportion z
- Binary search convergence; falls back to proportional overround on failure

### 7.5 Arbitrage Detection

Location: `pipelines/odds_updater.py: MarketOddsAggregator.detect_arbitrage()`

- Multi-leg arb scanning with bookmaker limit validation
- Minimum profit threshold 0.5%, banned bookmaker exclusion
- Execution feasibility scoring (0–100%)

### 7.6 Steam Move Detection

Location: `pipelines/odds_updater.py: SteamMoveDetector`

- 3+ sharp books (Pinnacle, Circa, Betfair) moving in same direction <60s
- Velocity, magnitude, false-positive probability tracking

### 7.7 Birth Process (Live In-Play)

Location: `dixon_robinson_live.py`, `analytics/live_odds_app.py`

- Time-inhomogeneous Poisson: rate increases after conceding (+30% urgency)
- Trailing team boosted; returns to baseline if scores level
- Recalculates live win/draw/loss + Over/Under probabilities

---

## 8. Strategic Recommendations

### 8.1 Short-Term (Next 4 Weeks — Pre-World Cup Readiness)

1. **Restore PostgreSQL health** — Add `restart: unless-stopped` on postgres service in `docker-compose.yml`.
2. **Wire dashboard to live DB** — Replace synthetic data in `World_Cup_2026.py` with queries against `worldcup_fixtures` table.
3. **Obtain API keys** — football-data.org free tier, OpenWeatherMap, Betfair developer account.
4. **Implement Bayesian updater** — `posterior = prior × likelihood` after each match result.
5. **Injury Impact UI** — Dropdown on dashboard: select player → "Rule Out" → re-run simulations.

### 8.2 Medium-Term (Next 3 Months — Tournament Live)

6. **Live score API integration** — Wire football-data.org `/matches` endpoint every 60 seconds during match windows.
7. **Shot map visualization** — StatsBomb open data + `mplsoccer`/`plotly` interactive pitch maps.
8. **Betfair exchange integration** — Real-time lay/back price comparison with model probabilities.
9. **Automated Telegram alerts** — Edge >5% + Kelly stake >1% → push notification.

### 8.3 Long-Term (Post-World Cup — Platform Expansion)

10. **Player-level futures markets** — Most Assists, Golden Glove, Young Player of the Tournament.
11. **Club football expansion** — Premier League, La Liga, Bundesliga season-long models.
12. **Mobile-friendly web app** — React frontend consuming the same PostgreSQL backend.
13. **Betting Journal feature** — Track placed bets, record P&L, compute realised Sharpe ratio.
14. **Model explainability** — Natural-language explanations for each value-bet flag.

### 8.4 Risk Management

- **Never exceed Kelly ¼.** Model probabilities are estimates with uncertainty.
- **Monitor Brier score weekly.** If >0.25, suspend betting and investigate model drift.
- **Diversify across markets:**
  - 40% tournament futures (group winner, to advance, winner)
  - 30% match markets (Over/Under, BTTS, Asian Handicap)
  - 20% player props (Golden Boot, shots on target, cards)
  - 10% in-play (live Asian Handicap, next goal)
- **Cap cumulative LAY liability at 30% of bankroll.**

---

## 9. Known Limitations & Roadmap

### 9.1 Current Limitations

| Issue | Severity | Mitigation |
|-------|----------|------------|
| No live API integration for scores | High | Wire football-data.org endpoint |
| No real-time odds feed | High | Betfair exchange API |
| PostgreSQL container instability | High | Health checks, restart policies, disk monitoring |
| Synthetic data in dashboards | Medium | Replace with DB queries |
| Limited historical shot data | Medium | Understat/FBref scraping |

### 9.2 Roadmap (Ranked by Impact)

| Priority | Item | Effort |
|----------|------|--------|
| P0 | PostgreSQL health + auto-restart | 1 day |
| P1 | Live API score feed integration | 3 days |
| P1 | Betfair exchange odds comparison | 5 days |
| P1 | Bayesian post-match updater | 2 days |
| P2 | Telegram/Slack automated alerting | 1 day |
| P2 | Shot map visualisation | 3 days |
| P3 | Mobile web app / responsive layout | 2 weeks |
| P3 | Club football season-long models | 4 weeks |

---

## 10. Appendix: File Reference

### 10.1 Key Files — World Cup 2026 Suite

| File | Lines | Purpose |
|------|-------|---------|
| `analytics/worldcup_models.py` | 1,248 | 15 model functions |
| `scripts/worldcup2026_data.py` | 617 | 5 data acquisition tasks |
| `pages/World_Cup_2026.py` | 376 | 6-tab Streamlit dashboard |
| `data/worldcup2026/fixtures.json` | — | 80 fixtures |
| `data/worldcup2026/groups.json` | — | 48 group assignments |
| `data/worldcup2026/squads.json` | — | 1,248 players |
| `data/worldcup2026/rankings_with_power.json` | — | 48 teams with power_rating |

### 10.2 Key Files — Core Platform

| File | Lines | Purpose |
|------|-------|---------|
| `core/utils.py` | 1,340 | Math engine |
| `core/db_models.py` | 761 | ORM |
| `core/base_collector.py` | 1,171 | Abstract collector |
| `core/websocket_manager.py` | 696 | Feed manager |
| `core/weather_collector.py` | 550 | Weather + venue |
| `pipelines/notifications.py` | 530 | Multi-channel alerts |
| `core/advanced_odds_scraper.py` | 524 | Selenium/BS4 |
| `analytics/backtester.py` | 762 | 15+ angles |
| `analytics/dashboard.py` | 519 | Betting console |
| `futures/future_markets.py` | 704 | Shin + hedging |

### 10.3 Quick Command Reference

```bash
# World Cup data
python scripts/worldcup2026_data.py scrape     # Schedule + groups
python scripts/worldcup2026_data.py squads     # Player lists
python scripts/worldcup2026_data.py rankings   # FIFA → power ratings
python scripts/worldcup2026_data.py etl        # Live ETL pipeline

# World Cup models
python analytics/worldcup_models.py all        # Models 1-7
python analytics/worldcup_models.py markets    # Models 8-15 (betting markets)

# General analytics
python analytics/xg_model.py --demo            # xG model demo
python analytics/poisson_scoreline.py          # Poisson match probs
python goal_glut_detector.py                   # Goal glut scan
python dixon_robinson_live.py                  # In-play birth process
python analytics/transfer_squad_efficiency.py  # Transfer sim + wage bill

# Automation
python scripts/schedule_crawler.py --dry-run   # Fixture fetch
python scripts/export_betting.py backtest      # Strategy backtest
python scripts/export_betting.py alert         # Slack alerts
python weekly_report.py                        # Friday PDF report

# Dashboard
streamlit run Betting_Report.py                # Main dashboard
# → Navigate to "World Cup 2026" in sidebar    # World Cup 6-tab page
```

---

*End of Report*
