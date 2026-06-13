"""
tests/conftest.py — Shared test fixtures for the sports collecting platform.

Provides:
* In-memory SQLite database with full schema
* Seeded Sport, Competition, Event, Participant rows
* Mock API response factories
* Sample configuration dicts
* Test bankroll ($10,000 standard)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from core.db_models import Base, Sport, Competition, Event, Participant, Market, Selection, Result

# ---------------------------------------------------------------------------
# Database fixture
# ---------------------------------------------------------------------------

@pytest.fixture(scope="function")
def db_session():
    """In-memory SQLite session with full schema."""
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()

@pytest.fixture(scope="function")
def session_factory():
    """Factory callable returning fresh in-memory session."""
    def _factory():
        engine = create_engine("sqlite:///:memory:", echo=False)
        Base.metadata.create_all(engine)
        return sessionmaker(bind=engine)()
    return _factory

# ---------------------------------------------------------------------------
# Seeded sport
# ---------------------------------------------------------------------------

@pytest.fixture(scope="function")
def seeded_sport(db_session):
    """Insert MLB sport row and return it."""
    sport = Sport(name="Major League Baseball", code="mlb", country_code="US", is_team_sport=True)
    db_session.add(sport)
    db_session.commit()
    return sport

@pytest.fixture(scope="function")
def seeded_competition(db_session, seeded_sport):
    """Insert MLB 2026 competition."""
    comp = Competition(sport_id=seeded_sport.id, name="MLB 2026 Regular Season", season="2026", status="active")
    db_session.add(comp)
    db_session.commit()
    return comp

@pytest.fixture(scope="function")
def seeded_event(db_session, seeded_competition):
    """Insert one MLB game."""
    ev = Event(competition_id=seeded_competition.id, name="Yankees @ Red Sox",
               start_time="2026-06-09T23:10:00Z", status="scheduled",
               venue="Fenway Park", country_code="US", round="Regular Season", external_id="717530")
    db_session.add(ev)
    db_session.flush()
    # Add participants
    db_session.add(Participant(event_id=ev.id, participant_type="team", name="New York Yankees", external_id="147", is_home=False))
    db_session.add(Participant(event_id=ev.id, participant_type="team", name="Boston Red Sox", external_id="111", is_home=True))
    db_session.commit()
    return ev

# ---------------------------------------------------------------------------
# Mock API responses
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_schedule_response():
    return {
        "dates": [{"date": "2026-06-09", "games": [
            {"gamePk": 717530, "gameDate": "2026-06-09T23:10:00Z",
             "status": {"abstractGameState": "Preview"},
             "teams": {"away": {"team": {"id": 147, "name": "Yankees"}}, "home": {"team": {"id": 111, "name": "Red Sox"}}},
             "venue": {"name": "Fenway Park"}, "gameType": "R"}
        ]}]
    }

@pytest.fixture
def mock_odds_response():
    return [{"bookmakers": [{"key": "draftkings", "markets": [
        {"key": "h2h", "outcomes": [{"name": "Yankees", "price": 1.85}, {"name": "Red Sox", "price": 2.05}]}
    ]}]}]

# ---------------------------------------------------------------------------
# Sample odds arrays for testing
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_odds_3way():
    """3-way market (soccer): home, draw, away."""
    return [2.50, 3.20, 2.90]

@pytest.fixture
def sample_odds_2way():
    """2-way market: team A, team B."""
    return [1.85, 2.05]

# ---------------------------------------------------------------------------
# Test bankroll
# ---------------------------------------------------------------------------

TEST_BANKROLL = 10000.0

@pytest.fixture
def test_bankroll():
    return TEST_BANKROLL

# ---------------------------------------------------------------------------
# Sample betting records for Van Smith's notebook tests
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_betting_record_100():
    """55-45 record over 100 bets at -110 (not significant)."""
    return {"wins": 55, "losses": 45, "pushes": 0, "total_bets": 100, "stake_per_bet": 110, "odds": 1.909}

@pytest.fixture
def sample_betting_record_500():
    """300-200 record over 500 bets at -110 (statistically significant)."""
    return {"wins": 300, "losses": 200, "pushes": 0, "total_bets": 500, "stake_per_bet": 110, "odds": 1.909}

@pytest.fixture
def sample_betting_record_1000():
    """Large sample for Monte Carlo / RoR testing."""
    return {"wins": 540, "losses": 460, "pushes": 0, "total_bets": 1000, "stake_per_bet": 100, "odds": 1.909}

# ---------------------------------------------------------------------------
# Mock collector configs
# ---------------------------------------------------------------------------

@pytest.fixture
def mlb_source_config():
    from core.base_collector import SourceConfig, SourceType
    return SourceConfig(name="mlb_stats", source_type=SourceType.API, base_url="https://statsapi.mlb.com/api/v1")

@pytest.fixture
def odds_source_config():
    from core.base_collector import SourceConfig, SourceType
    return SourceConfig(name="odds", source_type=SourceType.API, base_url="https://api.the-odds-api.com/v4", api_key="test-key")
