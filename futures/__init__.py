"""
futures/__init__.py

Exports the key public types for antepost futures.
"""

from futures.future_markets import (
    # Core engine
    AntepostFuturesCollector,
    # Analytics
    ShinProbabilityEstimator,
    KellyStakeCalculator,
    HedgingCalculator,
    PortfolioReporter,
    # Data structures
    FUTURES_MARKETS,
    CORRELATION_GROUPS,
    OddsMovement,
    OddsSnapshot,
    SteamAlert,
    ValueBet,
    OpenPosition,
    PortfolioReport,
    # DB manager
    FuturesMarketManager,
    # Helpers
    calculate_correlation_discount,
)

__all__ = [
    "AntepostFuturesCollector",
    "ShinProbabilityEstimator",
    "KellyStakeCalculator",
    "HedgingCalculator",
    "PortfolioReporter",
    "FUTURES_MARKETS",
    "CORRELATION_GROUPS",
    "FuturesMarketManager",
    "OddsMovement",
    "OddsSnapshot",
    "SteamAlert",
    "ValueBet",
    "OpenPosition",
    "PortfolioReport",
    "calculate_correlation_discount",
]
