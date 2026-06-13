"""
core/stats_models.py — SQLAlchemy models for player, driver, and team statistics.

Flexible schema: core fields are strongly typed; sport‑specific metrics
live in ``data`` (JSON blob) so the same table serves all six sports.

Tables:
- ``player_stat`` — per‑game or per‑season player metrics.
- ``driver_stat`` — per‑race driver metrics.
- ``team_stat`` — per‑game or per‑season team metrics.

Integrates with: ``core/db_models.py`` (Event, Participant), analytics pipeline.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
)

# re‑use the shared Base from db_models
from core.db_models import Base


# ===================================================================
# 1. PLAYER_STAT  — team‑sport player metrics
# ===================================================================

class PlayerStat(Base):
    """One row = one player in one game (or aggregated season snapshot)."""

    __tablename__ = "player_stat"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    sport_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # "mlb", "nrl", "afl", "fifa"
    season: Mapped[str] = mapped_column(String(9), nullable=False)                   # e.g. "2026"
    external_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)  # player ID from source API
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    team: Mapped[Optional[str]] = mapped_column(String(64))

    # event‑scoped (nullable — NULL = season aggregate)
    event_external_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # core metrics (most‑frequently queried columns for performance)
    games_played: Mapped[int] = mapped_column(Integer, default=1)

    # sport‑specific metrics stored as JSON (flexible)
    data: Mapped[str] = mapped_column(Text, default="{}")

    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("ix_player_stat_ext_evt", "external_id", "event_external_id"),
        Index("ix_player_stat_season", "sport_code", "season"),
    )

    def set_metrics(self, metrics: Dict[str, Any]):
        self.data = json.dumps(metrics, default=str)

    def get_metrics(self) -> Dict[str, Any]:
        return json.loads(self.data) if self.data else {}

    def __repr__(self):
        return f"<PlayerStat {self.name} {self.sport_code} {self.season}>"


# ===================================================================
# 2. DRIVER_STAT  — motorsport driver metrics
# ===================================================================

class DriverStat(Base):
    """One row = one driver in one race (or season‑aggregate)."""

    __tablename__ = "driver_stat"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    sport_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # "nascar", "indycar"
    season: Mapped[str] = mapped_column(String(9), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    team: Mapped[Optional[str]] = mapped_column(String(64))
    manufacturer: Mapped[Optional[str]] = mapped_column(String(64))

    event_external_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # core motorsport metrics
    finish_position: Mapped[Optional[int]] = mapped_column(Integer)
    starting_position: Mapped[Optional[int]] = mapped_column(Integer)
    laps_led: Mapped[int] = mapped_column(Integer, default=0)
    laps_completed: Mapped[int] = mapped_column(Integer, default=0)
    avg_speed: Mapped[Optional[float]] = mapped_column(Float)
    stage_points: Mapped[float] = mapped_column(Float, default=0.0)
    cautions_involved: Mapped[int] = mapped_column(Integer, default=0)

    # flexible extra data (pit‑stop times, sector speeds, push‑to‑pass, …)
    data: Mapped[str] = mapped_column(Text, default="{}")

    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("ix_driver_stat_ext_evt", "external_id", "event_external_id"),
        Index("ix_driver_stat_season", "sport_code", "season"),
    )

    def set_metrics(self, metrics: Dict[str, Any]):
        self.data = json.dumps(metrics, default=str)

    def get_metrics(self) -> Dict[str, Any]:
        return json.loads(self.data) if self.data else {}

    def __repr__(self):
        return f"<DriverStat {self.name} {self.sport_code} R{self.event_external_id} P{self.finish_position}>"


# ===================================================================
# 3. TEAM_STAT  — team‑level aggregate metrics
# ===================================================================

class TeamStat(Base):
    """One row = one team in one game (or season value)."""

    __tablename__ = "team_stat"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    sport_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    season: Mapped[str] = mapped_column(String(9), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)

    event_external_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    is_home: Mapped[bool] = mapped_column(default=True)

    # core team metrics
    off_rating: Mapped[Optional[float]] = mapped_column(Float)
    def_rating: Mapped[Optional[float]] = mapped_column(Float)
    net_rating: Mapped[Optional[float]] = mapped_column(Float)

    # flexible extra data
    data: Mapped[str] = mapped_column(Text, default="{}")

    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("ix_team_stat_ext_evt", "external_id", "event_external_id"),
        Index("ix_team_stat_season", "sport_code", "season"),
    )

    def set_metrics(self, metrics: Dict[str, Any]):
        self.data = json.dumps(metrics, default=str)

    def get_metrics(self) -> Dict[str, Any]:
        return json.loads(self.data) if self.data else {}

    def __repr__(self):
        return f"<TeamStat {self.name} {self.sport_code} {self.season}>"
