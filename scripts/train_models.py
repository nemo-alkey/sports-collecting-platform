"""
scripts/train_models.py — Automated XGBoost model training pipeline.

Pulls historical events + results from the database, engineers features,
trains XGBoost with hyperparameter tuning, calibrates probabilities,
evaluates performance, and promotes the best model via ModelRegistry.

Usage:
    python scripts/train_models.py                          # all sports
    python scripts/train_models.py --sport nfl              # single sport
    python scripts/train_models.py --force                  # skip new-data check
    python scripts/train_models.py --dry-run                # evaluate only, don't save
"""

from __future__ import annotations

import json, logging, os, sys, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# project root
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from core.db_models import create_session_factory, Event, Result, Sport, Competition
from analytics.model_trainer import (
    FeatureEngineer, PowerRatingModel, ModelMetrics,
    ModelRegistry, ModelPersistence, ModelPredictor,
)
from analytics.backtester import AngleBacktester

logger = logging.getLogger(__name__)

_DB_URL = os.getenv("SPORTS_DATABASE_URL", "sqlite:///sports.db")

# ===================================================================
# Config
# ===================================================================

TRAIN_CONFIG = {
    "mlb": {"min_events": 500, "test_season": 2024, "val_season": 2023, "roi_threshold": 1.0},
    "nfl": {"min_events": 150, "test_season": 2024, "val_season": 2023, "roi_threshold": 2.0},
    "nrl": {"min_events": 120, "test_season": 2024, "val_season": 2023, "roi_threshold": 2.0},
    "afl": {"min_events": 120, "test_season": 2024, "val_season": 2023, "roi_threshold": 2.0},
    "nascar": {"min_events": 25, "test_season": 2024, "val_season": 2023, "roi_threshold": 3.0},
    "indycar": {"min_events": 12, "test_season": 2024, "val_season": 2023, "roi_threshold": 3.0},
}


# ===================================================================
# Data loader
# ===================================================================

def _load_game_data(sport_code: str, session) -> Tuple[List[Dict], List[Dict], List[Dict]]:
    """Load historical game data, split into train / val / test by season."""
    cfg = TRAIN_CONFIG.get(sport_code, {})
    val_year = cfg.get("val_season", 2023)
    test_year = cfg.get("test_season", 2024)

    # Query events with results
    rows = (
        session.query(Event, Result)
        .join(Result, Result.event_id == Event.id)
        .join(Competition, Competition.id == Event.competition_id)
        .join(Sport, Sport.id == Competition.sport_id)
        .filter(Sport.code == sport_code)
        .filter(Event.status == "finished")
        .all()
    )

    games: List[Dict[str, Any]] = []
    for evt, res in rows:
        season = int(getattr(evt, "season", "2022") or "2022") if hasattr(evt, "season") else res.completed_at.year if res.completed_at else 2022
        games.append({
            "season": season,
            "home_team": getattr(evt, "home_team", "") or "",
            "away_team": getattr(evt, "away_team", "") or "",
            "spread": float(getattr(res, "margin", 0) or 0),
            "total": (getattr(res, "score_home", 0) or 0) + (getattr(res, "score_away", 0) or 0),
            "home_score": getattr(res, "score_home", 0) or 0,
            "away_score": getattr(res, "score_away", 0) or 0,
            "venue": getattr(evt, "venue", "") or "",
        })

    train = [g for g in games if g["season"] < val_year]
    val = [g for g in games if g["season"] == val_year]
    test = [g for g in games if g["season"] >= test_year]
    return train, val, test


# ===================================================================
# Training orchestrator
# ===================================================================

def train_sport(sport_code: str, *, force: bool = False, dry_run: bool = False) -> Optional[ModelMetrics]:
    """Train a power rating model for one sport.  Returns metrics or None if skipped."""
    cfg = TRAIN_CONFIG.get(sport_code, {})
    if not cfg:
        logger.warning("No training config for %s", sport_code)
        return None

    session = create_session_factory(_DB_URL)()
    try:
        train_data, val_data, test_data = _load_game_data(sport_code, session)
    finally:
        session.close()

    if len(train_data) < cfg["min_events"]:
        logger.warning("%s: insufficient data (%d < %d) — skipping", sport_code, len(train_data), cfg["min_events"])
        return None

    logger.info("%s: %d train / %d val / %d test games", sport_code, len(train_data), len(val_data), len(test_data))

    # ---- check if retraining is needed ----
    registry = ModelRegistry()
    best = registry.get_active(sport_code)
    if best and not force:
        # check if new data is substantial
        prev_count = best.training_samples if hasattr(best, "training_samples") else 0
        if len(train_data) - prev_count < 10:
            logger.info("%s: only %d new games since last train — skipping", sport_code, len(train_data) - prev_count)
            return None

    # ---- feature engineering + training ----
    model = PowerRatingModel(sport_code)
    metrics = model.train(train_data)

    if not metrics or metrics.training_samples == 0:
        return metrics

    # ---- evaluate on test set ----
    test_predictions = _evaluate_on_test(model, test_data, sport_code)
    logger.info("%s test: accuracy=%.3f, ROI=%.2f%%, Brier=%.4f",
                sport_code, test_predictions.get("accuracy", 0), test_predictions.get("roi", 0),
                test_predictions.get("brier", 0))

    # ---- save + promote ----
    if not dry_run:
        persistence = ModelPersistence()
        version = f"{sport_code}-v{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M')}"
        model.version = version
        persistence.save(model, version)

        registry.register(sport_code, version, metrics.mae, test_predictions.get("accuracy", 0))
        if test_predictions.get("roi", 0) > cfg.get("roi_threshold", 1.0):
            registry.set_active(sport_code, version)
            logger.info("%s: model %s promoted (ROI=%.2f%% > threshold %.1f%%)",
                        sport_code, version, test_predictions["roi"], cfg["roi_threshold"])
        else:
            logger.info("%s: model %s saved but not promoted (ROI=%.2f%%)", sport_code, version, test_predictions["roi"])

    return metrics


def train_all(*, force: bool = False, dry_run: bool = False) -> Dict[str, Optional[ModelMetrics]]:
    """Train models for all sports that have sufficient data."""
    results: Dict[str, Optional[ModelMetrics]] = {}
    for sport in TRAIN_CONFIG:
        try:
            results[sport] = train_sport(sport, force=force, dry_run=dry_run)
        except Exception:
            logger.exception("Training failed for %s", sport)
            results[sport] = None
    return results


# ===================================================================
# Evaluation helper
# ===================================================================

def _evaluate_on_test(model: PowerRatingModel, test_data: List[Dict], sport_code: str) -> Dict[str, Any]:
    """Compute accuracy, ROI, and Brier score on the test set."""
    if not test_data or model.model is None:
        return {"accuracy": 0, "roi": 0, "brier": 0}

    correct = 0; total = 0; stakes = 0; returns = 0; brier_sum = 0
    for g in test_data:
        context = {"home_rating": 1500, "away_rating": 1500, "hfa_boost": 2.5 if sport_code == "nfl" else 0}
        result = model.predict_spread(g["home_team"], g["away_team"], context)
        predicted_margin = result.predicted_spread
        actual_margin = g["home_score"] - g["away_score"]

        # directional accuracy
        if (predicted_margin > 0 and actual_margin > 0) or (predicted_margin < 0 and actual_margin < 0):
            correct += 1
        total += 1

        # ROI at -110 (bet on predicted side when model is confident)
        if abs(predicted_margin) > 3.0:
            win_prob = result.win_probability
            stakes += 110
            if (predicted_margin > 0) == (actual_margin > 0):
                returns += 110 * (0.909 + 1)  # win: stake returned + profit
            else:
                returns += 0  # loss

        # Brier score
        actual_binary = 1.0 if actual_margin > 0 else 0.0
        brier_sum += (win_prob - actual_binary) ** 2

    accuracy = correct / total if total > 0 else 0
    roi = (returns - stakes) / stakes * 100 if stakes > 0 else 0
    brier = brier_sum / total if total > 0 else 0

    return {"accuracy": round(accuracy, 4), "roi": round(roi, 2), "brier": round(brier, 4)}


# ===================================================================
# CLI
# ===================================================================

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    import argparse

    parser = argparse.ArgumentParser(description="Train XGBoost power rating models")
    parser.add_argument("--sport", default=None, help="single sport to train")
    parser.add_argument("--force", action="store_true", help="skip new-data check")
    parser.add_argument("--dry-run", action="store_true", help="evaluate only, don't save models")
    args = parser.parse_args()

    if args.sport:
        metrics = train_sport(args.sport, force=args.force, dry_run=args.dry_run)
        if metrics:
            print(f"{args.sport}: MAE={metrics.mae}, R²={metrics.r2}, samples={metrics.training_samples}")
        else:
            print(f"{args.sport}: skipped or failed")
    else:
        results = train_all(force=args.force, dry_run=args.dry_run)
        for sport, metrics in results.items():
            status = f"MAE={metrics.mae:.4f}" if metrics else "skipped"
            print(f"{sport:10s}: {status}")


if __name__ == "__main__":
    main()
