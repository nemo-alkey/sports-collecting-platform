"""
core/db_models.py — SQLAlchemy ORM models for the sports betting platform.

Extends the horse-racing schema to team / driver sports and adds a
full professional betting layer: bookmaker tracking, bet records,
bankroll history, and line movement analysis.

Schema layers
-------------
* **Core** (7 tables): Sport → Competition → Event → Participant / Market → Selection → Result
* **Betting** (4 new tables): Bookmaker, BetRecord, BankrollHistory, LineMovement
* **Extended fields**: power ratings, HFA factors, overround calcs, sharp money detection
"""

from __future__ import annotations

import enum
import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Column, Integer, String, Float, DateTime, Boolean, JSON,
    ForeignKey, UniqueConstraint, CheckConstraint, Index,
    create_engine,
    func, and_, or_, desc, asc, Table, Text, Enum, event
)
from sqlalchemy.orm import relationship, declarative_base, Session
from sqlalchemy.ext.declarative import declared_attr
import datetime
import json
from sqlalchemy.orm import relationship, declarative_base
from sqlalchemy.ext.declarative import declared_attr
import datetime
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    sessionmaker,
)

# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------


class Base(DeclarativeBase):
    """Shared declarative base for all ORM models."""


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class ParticipantType(str, enum.Enum):
    TEAM = "team"
    DRIVER = "driver"
    HORSE = "horse"
    JOCKEY = "jockey"
    PLAYER = "player"


class EventStatus(str, enum.Enum):
    SCHEDULED = "scheduled"
    LIVE = "live"
    FINISHED = "finished"
    POSTPONED = "postponed"
    CANCELLED = "cancelled"


class CompetitionStatus(str, enum.Enum):
    UPCOMING = "upcoming"
    ACTIVE = "active"
    COMPLETED = "completed"
    SUSPENDED = "suspended"


class BookmakerType(str, enum.Enum):
    SHARP = "SHARP"        # Pinnacle, Circa, Bookmaker.eu
    SQUARE = "SQUARE"      # recreational / public-facing
    MIXED = "MIXED"        # both sharp and public action
    EXCHANGE = "EXCHANGE"  # Betfair, Matchbook


class BetType(str, enum.Enum):
    STRAIGHT = "STRAIGHT"
    TEASER = "TEASER"
    PARLAY = "PARLAY"
    ARBITRAGE = "ARBITRAGE"
    MIDDLE = "MIDDLE"
    PROP = "PROP"
    LIVE = "LIVE"


class BetResult(str, enum.Enum):
    WIN = "WIN"
    LOSS = "LOSS"
    PUSH = "PUSH"
    VOID = "VOID"
    HALF_WIN = "HALF_WIN"
    HALF_LOSS = "HALF_LOSS"


class MovementCause(str, enum.Enum):
    SHARP_MONEY = "SHARP_MONEY"
    PUBLIC_MONEY = "PUBLIC_MONEY"
    INJURY_NEWS = "INJURY_NEWS"
    WEATHER = "WEATHER"
    LINE_RELEASE = "LINE_RELEASE"
    STEAM_MOVE = "STEAM_MOVE"
    REVERSE_LINE_MOVEMENT = "REVERSE_LINE_MOVEMENT"


class MarketType:
    # Racing baseline
    WIN = "WIN"
    PLACE = "PLACE"
    EXACTA = "EXACTA"
    TRIFECTA = "TRIFECTA"
    QUINELLA = "QUINELLA"
    FIRST4 = "FIRST4"
    EACH_WAY = "EACH_WAY"
    # Team sports
    HEAD_TO_HEAD = "HEAD_TO_HEAD"
    LINE = "LINE"
    OVER_UNDER = "OVER_UNDER"
    TOP_GOALSCORER = "TOP_GOALSCORER"
    FIRST_GOALSCORER = "FIRST_GOALSCORER"
    CORRECT_SCORE = "CORRECT_SCORE"
    HALF_TIME_FULL_TIME = "HALF_TIME_FULL_TIME"
    # Motorsports
    POLE_POSITION = "POLE_POSITION"
    PODIUM_FINISH = "PODIUM_FINISH"
    FASTEST_LAP = "FASTEST_LAP"
    # Futures
    CHAMPIONSHIP_WINNER = "CHAMPIONSHIP_WINNER"
    SEASON_WINNER = "SEASON_WINNER"
    RELEGATION = "RELEGATION"
    TOP_FINISH = "TOP_FINISH"
    # Betting-specific
    SPREAD = "SPREAD"
    TOTAL = "TOTAL"
    PROP = "PROP"
    FUTURES = "FUTURES"


# ---------------------------------------------------------------------------
# Helper — implied probability calculation
# ---------------------------------------------------------------------------


def implied_probability(
    odds: float,
    odds_format: str = "decimal",
    *,
    overround_adjustment: Optional[float] = None,
    adjustment_method: str = "basic",
) -> float:
    """Calculate implied probability from any odds format.

    *odds_format*: ``"decimal"``, ``"american"``, ``"fractional"``.
    *adjustment_method*: ``"basic"`` (1/odds), ``"multiplicative"`` (proportional),
    ``"shin"`` (Shin's method for longshot bias), ``"power"`` (power-law).
    """
    dec = _to_decimal(odds, odds_format)
    if dec <= 0:
        return 0.0
    imp = 1.0 / dec
    if overround_adjustment and adjustment_method == "multiplicative":
        imp = imp / overround_adjustment
    return round(imp, 6)


def _to_decimal(odds: float, fmt: str) -> float:
    if fmt == "american":
        if odds > 0:
            return 1.0 + odds / 100.0
        elif odds < 0:
            return 1.0 - 100.0 / odds
        return 1.0
    if fmt == "fractional":
        num, den = str(odds).split("/") if "/" in str(odds) else (str(odds), "1")
        return 1.0 + float(num) / float(den)
    return float(odds)  # decimal


# ---------------------------------------------------------------------------
# 1. BOOKMAKER
# ---------------------------------------------------------------------------


class Bookmaker(Base):
    __tablename__ = "bookmaker"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    bookmaker_type: Mapped[str] = mapped_column(
        String(16), default=BookmakerType.SQUARE.value
    )
    vig_percentage: Mapped[float] = mapped_column(Float, default=4.54)
    overround_tolerance: Mapped[float] = mapped_column(Float, default=0.02)
    reputation_score: Mapped[int] = mapped_column(Integer, default=50)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    base_url: Mapped[Optional[str]] = mapped_column(String(256))
    api_key_ref: Mapped[Optional[str]] = mapped_column(String(64))

    line_movements: Mapped[List["LineMovement"]] = relationship(
        back_populates="bookmaker", lazy="selectin"
    )

    def __repr__(self) -> str:
        return f"<Bookmaker {self.name} [{self.bookmaker_type}]>"


# ---------------------------------------------------------------------------
# 2. SPORT  (extended)
# ---------------------------------------------------------------------------


class Sport(Base):
    __tablename__ = "sport"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False, index=True)
    country_code: Mapped[Optional[str]] = mapped_column(String(2))
    is_team_sport: Mapped[bool] = mapped_column(Boolean, default=True)
    is_motorsport: Mapped[bool] = mapped_column(Boolean, default=False)
    season_structure: Mapped[Optional[str]] = mapped_column(String(32))
    key_numbers: Mapped[Optional[str]] = mapped_column(String(128))  # JSON: [3,7,10,14,17]

    competitions: Mapped[List["Competition"]] = relationship(back_populates="sport", lazy="selectin")

    def __repr__(self) -> str:
        return f"<Sport {self.code}>"


# ---------------------------------------------------------------------------
# 3. COMPETITION  (extended)
# ---------------------------------------------------------------------------


class Competition(Base):
    __tablename__ = "competition"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    sport_id: Mapped[int] = mapped_column(ForeignKey("sport.id", ondelete="RESTRICT"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    season: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    start_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    end_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default=CompetitionStatus.UPCOMING.value)
    external_id: Mapped[Optional[str]] = mapped_column(String(128), index=True, unique=True)
    market_efficiency_rating: Mapped[Optional[float]] = mapped_column(Float)

    __table_args__ = (
        UniqueConstraint("sport_id", "season", "name", name="uq_competition_sport_season_name"),
    )

    sport: Mapped["Sport"] = relationship(back_populates="competitions")
    events: Mapped[List["Event"]] = relationship(back_populates="competition", lazy="selectin")
    participants: Mapped[List["Participant"]] = relationship(
        back_populates="competition", foreign_keys="Participant.competition_id", lazy="selectin"
    )
    markets: Mapped[List["Market"]] = relationship(
        back_populates="competition", foreign_keys="Market.competition_id", lazy="selectin"
    )

    def __repr__(self) -> str:
        return f"<Competition {self.name} ({self.season})>"


# ---------------------------------------------------------------------------
# 4. EVENT  (extended)
# ---------------------------------------------------------------------------


class Event(Base):
    __tablename__ = "event"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    competition_id: Mapped[int] = mapped_column(ForeignKey("competition.id", ondelete="RESTRICT"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), default=EventStatus.SCHEDULED.value)
    venue: Mapped[Optional[str]] = mapped_column(String(128))
    country_code: Mapped[Optional[str]] = mapped_column(String(2))
    round: Mapped[Optional[str]] = mapped_column(String(64))
    external_id: Mapped[Optional[str]] = mapped_column(String(128), index=True)
    weather_conditions: Mapped[Optional[str]] = mapped_column(String(128))
    home_team_id: Mapped[Optional[int]] = mapped_column(ForeignKey("participant.id", use_alter=True, ondelete="SET NULL"), nullable=True)
    away_team_id: Mapped[Optional[int]] = mapped_column(ForeignKey("participant.id", use_alter=True, ondelete="SET NULL"), nullable=True)
    referee: Mapped[Optional[str]] = mapped_column(String(64))

    __table_args__ = (
        UniqueConstraint("competition_id", "external_id", name="uq_event_external"),
    )

    competition: Mapped["Competition"] = relationship(back_populates="events")
    participants: Mapped[List["Participant"]] = relationship(
        back_populates="event", foreign_keys="Participant.event_id", lazy="selectin"
    )
    markets: Mapped[List["Market"]] = relationship(
        back_populates="event", foreign_keys="Market.event_id", lazy="selectin"
    )
    results: Mapped[List["Result"]] = relationship(back_populates="event", lazy="selectin")
    line_movements: Mapped[List["LineMovement"]] = relationship(back_populates="event", lazy="selectin")

    def __repr__(self) -> str:
        return f"<Event {self.name} @ {self.start_time}>"


# ---------------------------------------------------------------------------
# 5. PARTICIPANT  (extended)
# ---------------------------------------------------------------------------


class Participant(Base):
    __tablename__ = "participant"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_id: Mapped[Optional[int]] = mapped_column(ForeignKey("event.id", use_alter=True, ondelete="CASCADE"), nullable=True, index=True)
    competition_id: Mapped[Optional[int]] = mapped_column(ForeignKey("competition.id", ondelete="CASCADE"), nullable=True, index=True)
    participant_type: Mapped[str] = mapped_column(String(16), default=ParticipantType.TEAM.value)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    short_name: Mapped[Optional[str]] = mapped_column(String(32))
    external_id: Mapped[Optional[str]] = mapped_column(String(128))
    is_home: Mapped[bool] = mapped_column(Boolean, default=False)
    seed: Mapped[Optional[int]] = mapped_column(Integer)
    grid_position: Mapped[Optional[int]] = mapped_column(Integer)
    saddle_number: Mapped[Optional[int]] = mapped_column(Integer)
    # Betting extensions
    power_rating: Mapped[Optional[float]] = mapped_column(Float)
    home_field_advantage_factor: Mapped[Optional[float]] = mapped_column(Float)
    momentum_rating: Mapped[Optional[float]] = mapped_column(Float)

    __table_args__ = (
        CheckConstraint("event_id IS NOT NULL OR competition_id IS NOT NULL", name="ck_participant_has_parent"),
        UniqueConstraint("event_id", "external_id", name="uq_participant_event_external"),
        UniqueConstraint("competition_id", "external_id", name="uq_participant_competition_external"),
    )

    event: Mapped[Optional["Event"]] = relationship(back_populates="participants", foreign_keys=[event_id])
    competition: Mapped[Optional["Competition"]] = relationship(back_populates="participants", foreign_keys=[competition_id])
    selections: Mapped[List["Selection"]] = relationship(back_populates="participant", lazy="selectin")
    winning_results: Mapped[List["Result"]] = relationship(
        back_populates="winner", foreign_keys="Result.winner_participant_id", lazy="selectin"
    )

    def __repr__(self) -> str:
        scope = f"evt:{self.event_id}" if self.event_id else f"comp:{self.competition_id}"
        return f"<Participant {self.name} [{self.participant_type}] @ {scope}>"


# ---------------------------------------------------------------------------
# 6. MARKET  (extended)
# ---------------------------------------------------------------------------

_market_event_idx = Index("ix_market_event_type", "event_id", "market_type")
_market_competition_idx = Index("ix_market_competition_type", "competition_id", "market_type")


class Market(Base):
    __tablename__ = "market"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_id: Mapped[Optional[int]] = mapped_column(ForeignKey("event.id", use_alter=True, ondelete="CASCADE"), nullable=True, index=True)
    competition_id: Mapped[Optional[int]] = mapped_column(ForeignKey("competition.id", ondelete="CASCADE"), nullable=True, index=True)
    market_type: Mapped[str] = mapped_column(String(32), nullable=False)
    market_name: Mapped[Optional[str]] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.datetime.now(datetime.timezone.utc))
    # Betting extensions
    overround_percentage: Mapped[Optional[float]] = mapped_column(Float)
    market_efficiency_score: Mapped[Optional[float]] = mapped_column(Float)
    is_sharp_money_detected: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        CheckConstraint("event_id IS NOT NULL OR competition_id IS NOT NULL", name="ck_market_has_parent"),
        _market_event_idx, _market_competition_idx,
    )

    event: Mapped[Optional["Event"]] = relationship(back_populates="markets", foreign_keys=[event_id])
    competition: Mapped[Optional["Competition"]] = relationship(back_populates="markets", foreign_keys=[competition_id])
    selections: Mapped[List["Selection"]] = relationship(
        back_populates="market", lazy="selectin", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        scope = f"evt:{self.event_id}" if self.event_id else f"comp:{self.competition_id}"
        return f"<Market {self.market_type} @ {scope}>"


# ---------------------------------------------------------------------------
# 7. SELECTION  (extended)
# ---------------------------------------------------------------------------


class Selection(Base):
    __tablename__ = "selection"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    market_id: Mapped[int] = mapped_column(ForeignKey("market.id", ondelete="CASCADE"), nullable=False, index=True)
    participant_id: Mapped[int] = mapped_column(ForeignKey("participant.id", ondelete="RESTRICT"), nullable=False, index=True)
    odds: Mapped[float] = mapped_column(Float, nullable=False)
    line: Mapped[Optional[float]] = mapped_column(Float)
    # Betting extensions
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.datetime.now(datetime.timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
    odds_american: Mapped[Optional[int]] = mapped_column(Integer)
    implied_probability: Mapped[Optional[float]] = mapped_column(Float)
    vig_contribution: Mapped[Optional[float]] = mapped_column(Float)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.datetime.now(datetime.timezone.utc), index=True
    )
    # Settlement
    result_position: Mapped[Optional[int]] = mapped_column(Integer)
    result_margin: Mapped[Optional[float]] = mapped_column(Float)
    result_score: Mapped[Optional[str]] = mapped_column(String(32))
    settled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("market_id", "participant_id", name="uq_selection_market_participant"),
    )

    market: Mapped["Market"] = relationship(back_populates="selections")
    participant: Mapped["Participant"] = relationship(back_populates="selections")

    def __repr__(self) -> str:
        return f"<Selection {self.participant_id} @ {self.odds}>"


# ---------------------------------------------------------------------------
# 8. RESULT  (unchanged)
# ---------------------------------------------------------------------------


class Result(Base):
    __tablename__ = "result"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("event.id", use_alter=True, ondelete="CASCADE"), nullable=False, index=True)
    winner_participant_id: Mapped[Optional[int]] = mapped_column(ForeignKey("participant.id", ondelete="RESTRICT"), nullable=True)
    result_type: Mapped[str] = mapped_column(String(32), default="FINAL")
    margin: Mapped[Optional[float]] = mapped_column(Float)
    score_home: Mapped[Optional[int]] = mapped_column(Integer)
    score_away: Mapped[Optional[int]] = mapped_column(Integer)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="official")
    score_detail: Mapped[Optional[str]] = mapped_column(Text)

    event: Mapped["Event"] = relationship(back_populates="results")
    winner: Mapped[Optional["Participant"]] = relationship(
        back_populates="winning_results", foreign_keys=[winner_participant_id]
    )

    def __repr__(self) -> str:
        return f"<Result evt:{self.event_id} type:{self.result_type}>"


# ---------------------------------------------------------------------------
# 9. BET_RECORD  (NEW)
# ---------------------------------------------------------------------------


class BetRecord(Base):
    """Van Smith-style bet tracking notebook.

    Every bet placed is logged with stake, Kelly fraction, expected value,
    the angle used, and the result.  Supports psychological tracking via
    ``emotional_state_rating``.
    """

    __tablename__ = "bet_record"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    selection_id: Mapped[int] = mapped_column(ForeignKey("selection.id", ondelete="RESTRICT"), nullable=False, index=True)
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.datetime.now(datetime.timezone.utc))
    stake_amount: Mapped[float] = mapped_column(Float, nullable=False)
    unit_size: Mapped[float] = mapped_column(Float, default=1.0)
    kelly_fraction_used: Mapped[Optional[float]] = mapped_column(Float, default=0.25)
    bet_type: Mapped[str] = mapped_column(String(16), default=BetType.STRAIGHT.value)
    expected_value_calculated: Mapped[Optional[float]] = mapped_column(Float)
    result: Mapped[Optional[str]] = mapped_column(String(16))
    profit_loss: Mapped[Optional[float]] = mapped_column(Float)
    angle_used: Mapped[Optional[str]] = mapped_column(String(64))
    emotional_state_rating: Mapped[Optional[int]] = mapped_column(Integer)  # 1-10
    notes: Mapped[Optional[str]] = mapped_column(Text)
    settled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    selection: Mapped["Selection"] = relationship()

    __table_args__ = (
        Index("ix_bet_record_placed", "placed_at"),
        Index("ix_bet_record_result", "result"),
    )

    def __repr__(self) -> str:
        return f"<BetRecord {self.bet_type} {self.result} ${self.stake_amount:.0f}>"


# ---------------------------------------------------------------------------
# 10. BANKROLL_HISTORY  (NEW)
# ---------------------------------------------------------------------------


class BankrollHistory(Base):
    """Daily bankroll snapshot for risk-of-ruin and drawdown analysis."""

    __tablename__ = "bankroll_history"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    starting_balance: Mapped[float] = mapped_column(Float, nullable=False)
    ending_balance: Mapped[float] = mapped_column(Float, nullable=False)
    risk_of_ruin_calculated: Mapped[Optional[float]] = mapped_column(Float)
    largest_drawdown: Mapped[Optional[float]] = mapped_column(Float)
    current_streak: Mapped[int] = mapped_column(Integer, default=0)
    bets_placed: Mapped[int] = mapped_column(Integer, default=0)
    bets_won: Mapped[int] = mapped_column(Integer, default=0)
    total_staked: Mapped[float] = mapped_column(Float, default=0.0)
    total_returned: Mapped[float] = mapped_column(Float, default=0.0)

    @property
    def profit(self) -> float:
        return self.ending_balance - self.starting_balance

    @property
    def roi_pct(self) -> float:
        if self.total_staked == 0:
            return 0.0
        return (self.total_returned - self.total_staked) / self.total_staked * 100

    def __repr__(self) -> str:
        return f"<Bankroll {self.date.date()} ${self.ending_balance:.0f}>"


# ---------------------------------------------------------------------------
# 11. LINE_MOVEMENT  (NEW)
# ---------------------------------------------------------------------------


class LineMovement(Base):
    """Time-series of odds changes per event/bookmaker.

    Indexed for fast queries like "show me all steam moves in the last hour."
    """

    __tablename__ = "line_movement"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("event.id", use_alter=True, ondelete="CASCADE"), nullable=False)
    bookmaker_id: Mapped[int] = mapped_column(ForeignKey("bookmaker.id", ondelete="CASCADE"), nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.datetime.now(datetime.timezone.utc))
    market_type: Mapped[str] = mapped_column(String(32), nullable=False)
    old_odds: Mapped[float] = mapped_column(Float, nullable=False)
    new_odds: Mapped[float] = mapped_column(Float, nullable=False)
    movement_cause: Mapped[Optional[str]] = mapped_column(String(32))
    # denormalised for fast queries
    pct_change: Mapped[Optional[float]] = mapped_column(Float)

    event: Mapped["Event"] = relationship(back_populates="line_movements")
    bookmaker: Mapped["Bookmaker"] = relationship(back_populates="line_movements")

    __table_args__ = (
        Index("ix_line_movement_evt_book_ts", "event_id", "bookmaker_id", "timestamp"),
    )

    def __repr__(self) -> str:
        return f"<LineMovement evt:{self.event_id} {self.old_odds:.2f}→{self.new_odds:.2f}>"


# ---------------------------------------------------------------------------
# 12. ODDS_SNAPSHOT  (NEW)
# ---------------------------------------------------------------------------


class OddsSnapshot(Base):
    """Complete odds snapshot for historical movement analysis.

    Stored as a JSON blob keyed by (event_id, timestamp).  Used by
    ``OddsStorage`` for traceability, chart data, and replay.
    """

    __tablename__ = "odds_snapshot"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("event.id", use_alter=True, ondelete="CASCADE"), nullable=False, index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.datetime.now(datetime.timezone.utc))
    source: Mapped[Optional[str]] = mapped_column(String(64))         # bookmaker or provider name
    market_type: Mapped[Optional[str]] = mapped_column(String(32))    # WIN / SPREAD / TOTAL / …
    data: Mapped[str] = mapped_column(Text, nullable=False)           # JSON blob

    event: Mapped["Event"] = relationship()

    __table_args__ = (
        Index("ix_odds_snapshot_evt_ts", "event_id", "timestamp"),
        Index("ix_odds_snapshot_source_ts", "source", "timestamp"),
    )

    def __repr__(self) -> str:
        return f"<OddsSnapshot evt:{self.event_id} {self.timestamp.isoformat()}>"


# ---------------------------------------------------------------------------
# 16. DEVICE_TOKEN  (NEW)
# ---------------------------------------------------------------------------


class DeviceToken(Base):
    """FCM device token for push notifications."""

    __tablename__ = "device_token"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    token: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    user_id: Mapped[Optional[str]] = mapped_column(String(64))   # optional user identifier
    platform: Mapped[Optional[str]] = mapped_column(String(16))  # "ios" / "android" / "web"
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.datetime.now(datetime.timezone.utc))
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(default=True)

    def __repr__(self) -> str:
        return f"<DeviceToken {self.token[:12]}… {self.platform}>"


# ---------------------------------------------------------------------------
# 15. PLAYER_ROSTER  (NEW)
# ---------------------------------------------------------------------------


class PlayerRoster(Base):
    """One player in a competition roster (e.g. FIFA World Cup squad)."""

    __tablename__ = "player_roster"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    participant_id: Mapped[int] = mapped_column(ForeignKey("participant.id", ondelete="CASCADE"), nullable=False, index=True)
    competition_id: Mapped[int] = mapped_column(ForeignKey("competition.id", ondelete="CASCADE"), nullable=False, index=True)
    team: Mapped[str] = mapped_column(String(64), nullable=False)       # FIFA country code
    position: Mapped[Optional[str]] = mapped_column(String(32))         # GK / DEF / MID / FWD
    jersey_number: Mapped[Optional[int]] = mapped_column(Integer)

    participant: Mapped["Participant"] = relationship()

    __table_args__ = (
        UniqueConstraint("participant_id", "competition_id", name="uq_roster_player_comp"),
    )

    def __repr__(self) -> str:
        return f"<PlayerRoster {self.team} #{self.jersey_number or '?'} {self.position or '?'}>"


# ---------------------------------------------------------------------------
# 14. INJURY_REPORT  (NEW)
# ---------------------------------------------------------------------------


class InjuryReport(Base):
    """One injury / team‑news item scraped by ``pipelines/injury_monitor.py``."""

    __tablename__ = "injury_report"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    sport_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    player_name: Mapped[str] = mapped_column(String(128), nullable=False)
    team: Mapped[Optional[str]] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False)       # healthy / questionable / out / …
    impact: Mapped[str] = mapped_column(String(16), default="LOW")         # CRITICAL / HIGH / MEDIUM / LOW
    body_part: Mapped[Optional[str]] = mapped_column(String(32))
    summary: Mapped[Optional[str]] = mapped_column(Text)
    source_url: Mapped[Optional[str]] = mapped_column(String(512))
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.datetime.now(datetime.timezone.utc))

    __table_args__ = (
        Index("ix_injury_sport_player", "sport_code", "player_name"),
        Index("ix_injury_detected", "detected_at"),
    )

    def __repr__(self):
        return f"<InjuryReport {self.player_name} {self.status}>"


# ---------------------------------------------------------------------------
# 13. LIVE_SNAPSHOT  (NEW)
# ---------------------------------------------------------------------------


class LiveSnapshot(Base):
    """Per‑event live state snapshot for replay and in‑play analysis.

    Stored every polling interval for active events.  The ``data`` JSON
    blob holds the full raw payload from the upstream live feed.
    """

    __tablename__ = "live_snapshot"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("event.id", use_alter=True, ondelete="CASCADE"), nullable=False, index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.datetime.now(datetime.timezone.utc))
    state: Mapped[str] = mapped_column(String(16), nullable=False)    # pre / live / finished …
    home_score: Mapped[float] = mapped_column(Float, default=0.0)
    away_score: Mapped[float] = mapped_column(Float, default=0.0)
    period: Mapped[int] = mapped_column(Integer, default=0)
    clock: Mapped[Optional[str]] = mapped_column(String(32))
    data: Mapped[str] = mapped_column(Text, default="{}")             # JSON blob

    event: Mapped["Event"] = relationship()

    __table_args__ = (
        Index("ix_live_snapshot_evt_ts", "event_id", "timestamp"),
    )

    def __repr__(self) -> str:
        return f"<LiveSnapshot evt:{self.event_id} {self.state} {self.timestamp.isoformat()}>"


# ---------------------------------------------------------------------------
# Engine / session factory
# ---------------------------------------------------------------------------


def create_session_factory(
    database_url: str = "sqlite:///sports.db",
    *,
    echo: bool = False,
) -> sessionmaker[Session]:
    engine = create_engine(database_url, echo=echo)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def init_db(database_url: str = "sqlite:///sports.db", *, echo: bool = False) -> None:
    engine = create_engine(database_url, echo=echo)
    Base.metadata.create_all(engine)

class SGMCombination(Base):
    __tablename__ = "sgm_combination"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("event.id", use_alter=True), nullable=False)
    combination_name = Column(String, nullable=False)
    legs = Column(JSON, nullable=False)
    combined_odds = Column(Float, nullable=False)
    fair_odds = Column(Float, nullable=True)
    scraped_at = Column(DateTime, server_default=func.now())


def get_session():
    """Return a new SQLAlchemy session, respecting SPORTS_DATABASE_URL env var."""
    import os
    from sqlalchemy.orm import sessionmaker

    database_url = os.environ.get("SPORTS_DATABASE_URL", "sqlite:///sports.db")
    engine = create_engine(database_url, echo=False)
    Session = sessionmaker(bind=engine)
    return Session()
