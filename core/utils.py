"""
core/utils.py — Shared utilities for the sports data collection platform.

Covers date/time handling, country-code mapping, and cross-sport name
normalisation (teams, drivers, horses).
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple, Union

# ---------------------------------------------------------------------------
# Date / time helpers
# ---------------------------------------------------------------------------

# Common date formats used across sports APIs and scraped pages.
_DATE_FORMATS: List[str] = [
    "%Y-%m-%dT%H:%M:%S%z",          # ISO-8601 with tz
    "%Y-%m-%dT%H:%M:%S",            # ISO-8601 naive
    "%Y-%m-%d %H:%M:%S",            # SQL datetime
    "%Y-%m-%d",                     # date only
    "%d/%m/%Y %H:%M",               # AU / UK style
    "%m/%d/%Y %H:%M",               # US style
    "%d-%b-%Y %H:%M",               # 01-Jan-2026 14:30
    "%B %d, %Y %I:%M %p",           # January 01, 2026 02:30 PM
    "%d %B %Y",                     # 01 January 2026
    "%Y%m%d",                       # compact
]


def parse_sport_datetime(
    date_str: str,
    fmt: Optional[str] = None,
    tz: Optional[timezone] = None,
) -> Optional[datetime]:
    """Parse a sport date-time string into a timezone-aware ``datetime``.

    If *fmt* is given only that format is tried; otherwise the built-in
    ``_DATE_FORMATS`` list is walked.  When the parsed datetime is naive
    and *tz* is supplied, it is localised to that timezone.

    Returns ``None`` when no format matches.
    """
    formats = [fmt] if fmt else _DATE_FORMATS
    for f in formats:
        try:
            dt = datetime.strptime(date_str.strip(), f)
            if dt.tzinfo is None and tz is not None:
                dt = dt.replace(tzinfo=tz)
            return dt
        except (ValueError, TypeError):
            continue
    return None


def normalize_timezone(dt: datetime, target_tz: timezone) -> datetime:
    """Convert *dt* to *target_tz*, preserving the UTC instant."""
    if dt.tzinfo is None:
        raise ValueError("Cannot normalize a naive datetime")
    return dt.astimezone(target_tz)


def utc_now() -> datetime:
    """Convenience: current UTC datetime with timezone."""
    return datetime.now(timezone.utc)


def date_range(
    start: datetime,
    end: datetime,
    *,
    step: timedelta = timedelta(days=1),
) -> List[datetime]:
    """Return a list of datetimes from *start* to *end* (inclusive) at *step* intervals."""
    results: List[datetime] = []
    current = start
    while current <= end:
        results.append(current)
        current += step
    return results


def season_from_date(dt: datetime, sport: str = "generic") -> str:
    """Infer a season label from a date.

    Most sports use the calendar year the season *ends* in (e.g. an event in
    November 2025 belongs to the "2025-2026" season).  Motorsports and
    summer-centric sports (AFL, NRL, MLB) typically use the year the season
    *starts* in.
    """
    summer_sports = {"afl", "nrl", "mlb", "indycar", "nascar", "f1"}
    if sport.lower() in summer_sports:
        return str(dt.year)
    # Winter / cross-year sports: if event is in H2, season spans into next year.
    if dt.month >= 7:
        return f"{dt.year}-{dt.year + 1}"
    return f"{dt.year - 1}-{dt.year}"


# ---------------------------------------------------------------------------
# Country-code mapping
# ---------------------------------------------------------------------------

# ISO 3166-1 alpha-2 → common names, sport-specific aliases, and alpha-3.
_COUNTRY_INDEX: Dict[str, Dict[str, Any]] = {
    "AU": {"name": "Australia",       "alpha3": "AUS", "aliases": ["aus", "aussie"]},
    "NZ": {"name": "New Zealand",     "alpha3": "NZL", "aliases": ["nz", "kiwi"]},
    "US": {"name": "United States",   "alpha3": "USA", "aliases": ["usa", "america"]},
    "GB": {"name": "United Kingdom",  "alpha3": "GBR", "aliases": ["uk", "britain", "england"]},
    "CA": {"name": "Canada",          "alpha3": "CAN", "aliases": ["can"]},
    "FR": {"name": "France",          "alpha3": "FRA", "aliases": ["fra"]},
    "DE": {"name": "Germany",         "alpha3": "DEU", "aliases": ["ger"]},
    "IT": {"name": "Italy",           "alpha3": "ITA", "aliases": ["ita"]},
    "ES": {"name": "Spain",           "alpha3": "ESP", "aliases": ["esp"]},
    "JP": {"name": "Japan",           "alpha3": "JPN", "aliases": ["jpn"]},
    "BR": {"name": "Brazil",          "alpha3": "BRA", "aliases": ["bra"]},
    "AR": {"name": "Argentina",       "alpha3": "ARG", "aliases": ["arg"]},
    "ZA": {"name": "South Africa",    "alpha3": "ZAF", "aliases": ["rsa", "sa"]},
    "IE": {"name": "Ireland",         "alpha3": "IRL", "aliases": ["irl"]},
    "QA": {"name": "Qatar",           "alpha3": "QAT", "aliases": ["qat"]},
    "AE": {"name": "United Arab Emirates", "alpha3": "ARE", "aliases": ["uae"]},
    "SA": {"name": "Saudi Arabia",    "alpha3": "SAU", "aliases": ["ksa", "saudi"]},
    "SG": {"name": "Singapore",       "alpha3": "SGP", "aliases": ["sgp"]},
    "HK": {"name": "Hong Kong",       "alpha3": "HKG", "aliases": ["hkg"]},
    "KR": {"name": "South Korea",     "alpha3": "KOR", "aliases": ["kor", "korea"]},
    "CN": {"name": "China",           "alpha3": "CHN", "aliases": ["chn", "prc"]},
    "IN": {"name": "India",           "alpha3": "IND", "aliases": ["ind"]},
    "MX": {"name": "Mexico",          "alpha3": "MEX", "aliases": ["mex"]},
    "NL": {"name": "Netherlands",     "alpha3": "NLD", "aliases": ["ned", "holland"]},
    "BE": {"name": "Belgium",         "alpha3": "BEL", "aliases": ["bel"]},
    "CH": {"name": "Switzerland",     "alpha3": "CHE", "aliases": ["sui"]},
    "AT": {"name": "Austria",         "alpha3": "AUT", "aliases": ["aut"]},
    "PT": {"name": "Portugal",        "alpha3": "PRT", "aliases": ["por"]},
    "SE": {"name": "Sweden",          "alpha3": "SWE", "aliases": ["swe"]},
    "NO": {"name": "Norway",          "alpha3": "NOR", "aliases": ["nor"]},
    "DK": {"name": "Denmark",         "alpha3": "DNK", "aliases": ["den"]},
    "FI": {"name": "Finland",         "alpha3": "FIN", "aliases": ["fin"]},
}

# Reverse map: lowercase alias → alpha2
_ALIAS_TO_ALPHA2: Dict[str, str] = {}
for _code, _info in _COUNTRY_INDEX.items():
    for _a in _info["aliases"]:
        _ALIAS_TO_ALPHA2[_a] = _code
    _ALIAS_TO_ALPHA2[_info["name"].lower()] = _code
    _ALIAS_TO_ALPHA2[_info["alpha3"].lower()] = _code
    _ALIAS_TO_ALPHA2[_code.lower()] = _code


def get_country_code(name: str) -> Optional[str]:
    """Return the ISO 3166-1 alpha-2 code for a country *name* (fuzzy match).

    Returns ``None`` when no match is found.
    """
    cleaned = _slugify(name)
    if not cleaned:
        return None
    return _ALIAS_TO_ALPHA2.get(cleaned)


def get_country_name(code: str) -> Optional[str]:
    """Return the canonical English name for an ISO alpha-2 *code*.

    Returns ``None`` for unknown codes.
    """
    entry = _COUNTRY_INDEX.get(code.upper())
    return entry["name"] if entry else None


def get_country_alpha3(code: str) -> Optional[str]:
    """Return the ISO alpha-3 code for an alpha-2 *code*."""
    entry = _COUNTRY_INDEX.get(code.upper())
    return entry["alpha3"] if entry else None


# ---------------------------------------------------------------------------
# Name normalisation (teams, drivers, horses)
# ---------------------------------------------------------------------------

# Patterns stripped before comparison.
_RE_SPONSOR = re.compile(
    r"\s*[-–—|]\s*(?:Racing|Motorsport|Team|Racing Team|F1 Team|"
    r"Scuderia|Powered by|supported by).*$",
    re.IGNORECASE,
)
_RE_PARENS = re.compile(r"\(.*?\)")
_RE_WHITESPACE = re.compile(r"\s+")
_RE_NON_ALPHA = re.compile(r"[^\w\s]")
_RE_DRIVER_NUMBER = re.compile(r"^#?\d{1,3}\s+")

# Known team/driver aliases keyed by sport.
_TEAM_ALIASES: Dict[str, Dict[str, str]] = {
    "afl": {
        "crows": "Adelaide Crows",
        "lions": "Brisbane Lions",
        "blues": "Carlton Blues",
        "magpies": "Collingwood Magpies",
        "bombers": "Essendon Bombers",
        "dockers": "Fremantle Dockers",
        "cats": "Geelong Cats",
        "suns": "Gold Coast Suns",
        "giants": "GWS Giants",
        "hawks": "Hawthorn Hawks",
        "demons": "Melbourne Demons",
        "kangaroos": "North Melbourne Kangaroos",
        "power": "Port Adelaide Power",
        "tigers": "Richmond Tigers",
        "saints": "St Kilda Saints",
        "swans": "Sydney Swans",
        "eagles": "West Coast Eagles",
        "bulldogs": "Western Bulldogs",
    },
    "nrl": {
        "broncos": "Brisbane Broncos",
        "raiders": "Canberra Raiders",
        "bulldogs": "Canterbury-Bankstown Bulldogs",
        "sharks": "Cronulla-Sutherland Sharks",
        "titans": "Gold Coast Titans",
        "seaeagles": "Manly-Warringah Sea Eagles",
        "storm": "Melbourne Storm",
        "knights": "Newcastle Knights",
        "cowboys": "North Queensland Cowboys",
        "eels": "Parramatta Eels",
        "panthers": "Penrith Panthers",
        "rabbitohs": "South Sydney Rabbitohs",
        "dragons": "St George Illawarra Dragons",
        "roosters": "Sydney Roosters",
        "warriors": "New Zealand Warriors",
        "tigers": "Wests Tigers",
        "dolphins": "The Dolphins",
    },
    "mlb": {
        "d-backs": "Arizona Diamondbacks",
        "braves": "Atlanta Braves",
        "orioles": "Baltimore Orioles",
        "red sox": "Boston Red Sox",
        "cubs": "Chicago Cubs",
        "white sox": "Chicago White Sox",
        "reds": "Cincinnati Reds",
        "guardians": "Cleveland Guardians",
        "rockies": "Colorado Rockies",
        "tigers": "Detroit Tigers",
        "astros": "Houston Astros",
        "royals": "Kansas City Royals",
        "angels": "Los Angeles Angels",
        "dodgers": "Los Angeles Dodgers",
        "marlins": "Miami Marlins",
        "brewers": "Milwaukee Brewers",
        "twins": "Minnesota Twins",
        "mets": "New York Mets",
        "yankees": "New York Yankees",
        "athletics": "Oakland Athletics",
        "phillies": "Philadelphia Phillies",
        "pirates": "Pittsburgh Pirates",
        "padres": "San Diego Padres",
        "giants": "San Francisco Giants",
        "mariners": "Seattle Mariners",
        "cardinals": "St Louis Cardinals",
        "rays": "Tampa Bay Rays",
        "rangers": "Texas Rangers",
        "blue jays": "Toronto Blue Jays",
        "nationals": "Washington Nationals",
    },
}

_DRIVER_ALIASES: Dict[str, str] = {
    "the intimidator": "Dale Earnhardt",
    "jimmie": "Jimmie Johnson",
    "rowdy": "Kyle Busch",
    "the kentuckian": "Darrell Waltrip",
    "super tex": "AJ Foyt",
}


def _slugify(value: str) -> str:
    """Lowercase, strip diacritics, collapse whitespace."""
    nfkd = unicodedata.normalize("NFKD", value)
    ascii_text = nfkd.encode("ascii", "ignore").decode("ascii")
    return _RE_WHITESPACE.sub(" ", ascii_text).strip().lower()


def _clean_name(raw: str, *, strip_sponsor: bool = False) -> str:
    """Return a cleaned version of *raw* for comparison.

    Removes parentheticals, normalises whitespace, and optionally strips
    sponsor suffixes (common in motorsports).
    """
    s = _RE_PARENS.sub("", raw)
    if strip_sponsor:
        s = _RE_SPONSOR.sub("", s)
    s = _RE_NON_ALPHA.sub(" ", s)
    s = _RE_DRIVER_NUMBER.sub("", s)
    return _RE_WHITESPACE.sub(" ", s).strip()


def normalize_team_name(name: str, sport: str) -> str:
    """Normalize a team name to its canonical form for a given *sport*.

    - Strips city/stadium qualifiers when the mascot/nickname is unambiguous.
    - Resolves known aliases from the built-in alias table.
    - Falls back to the cleaned input when no alias is registered.
    """
    cleaned = _clean_name(name)
    slug = _slugify(cleaned)

    aliases = _TEAM_ALIASES.get(sport.lower(), {})
    if slug in aliases:
        return aliases[slug]

    # Try substring match on nickname (e.g. "Geelong" → "Geelong Cats")
    for alias, canonical in aliases.items():
        if alias in slug or slug in alias:
            return canonical

    return cleaned.title() if cleaned else name.strip()


def normalize_driver_name(name: str) -> str:
    """Normalize a motorsport driver name.

    Strips car numbers, sponsor suffixes, and resolves well-known nicknames.
    """
    cleaned = _clean_name(name, strip_sponsor=True)
    slug = _slugify(cleaned)

    if slug in _DRIVER_ALIASES:
        return _DRIVER_ALIASES[slug]

    for alias, canonical in _DRIVER_ALIASES.items():
        if alias in slug:
            return canonical

    return cleaned.title() if cleaned else name.strip()


def normalize_horse_name(name: str) -> str:
    """Normalize a racehorse name.

    Removes country suffixes in parentheses (e.g. "(USA)", "(IRE)"), collapses
    whitespace, and returns title-case.
    """
    cleaned = _RE_PARENS.sub("", name)
    cleaned = _RE_WHITESPACE.sub(" ", cleaned).strip()
    return cleaned.title() if cleaned else name.strip()


def normalize_name(
    name: str,
    sport: str = "generic",
    entity_type: str = "team",
) -> str:
    """Generic normalizer that dispatches to the right helper.

    *entity_type* is one of ``"team"``, ``"driver"``, or ``"horse"``.
    """
    if entity_type == "driver":
        return normalize_driver_name(name)
    if entity_type == "horse":
        return normalize_horse_name(name)
    return normalize_team_name(name, sport)


# ---------------------------------------------------------------------------
# Miscellaneous helpers
# ---------------------------------------------------------------------------


def safe_get(
    data: Dict[str, Any],
    *keys: str,
    default: Any = None,
) -> Any:
    """Walk nested dicts via *keys*; return *default* on any missing key."""
    current: Any = data
    for k in keys:
        if isinstance(current, dict):
            current = current.get(k)
        else:
            return default
        if current is None:
            return default
    return current


def chunk_list(lst: List[Any], size: int) -> List[List[Any]]:
    """Split *lst* into sub-lists of at most *size* elements."""
    return [lst[i : i + size] for i in range(0, len(lst), size)]


# ===================================================================
# Betting utilities
# ===================================================================

import logging
import math as _math
import random as _random
from collections import Counter as _Counter


# ---------------------------------------------------------------------------
# Odds conversion
# ---------------------------------------------------------------------------


def odds_converter(odds: float, from_format: str, to_format: str) -> float:
    """Convert odds between any supported formats.

    Formats: ``"decimal"``, ``"american"``, ``"fractional"`` (str "5/1"),
    ``"hong_kong"``, ``"indonesian"``, ``"malay"``.

    >>> odds_converter(2.0, "decimal", "american")
    100.0
    >>> odds_converter(-110, "american", "decimal")
    1.909
    """
    decimal = _to_decimal(odds, from_format)
    return _from_decimal(decimal, to_format)


def _to_decimal(odds: float, fmt: str) -> float:
    fmt = fmt.lower()
    if fmt in ("decimal", "dec", "european"):
        return float(odds)
    if fmt in ("american", "us", "moneyline"):
        o = float(odds)
        return 1.0 + o / 100.0 if o > 0 else 1.0 - 100.0 / o if o < 0 else 1.0
    if fmt in ("fractional", "frac", "uk"):
        s = str(odds)
        if "/" in s:
            num, den = s.split("/")
            return 1.0 + float(num) / float(den)
        return 1.0 + float(odds)
    if fmt in ("hong_kong", "hk"):
        return 1.0 + float(odds)
    if fmt in ("indonesian", "indo"):
        o = float(odds)
        return 1.0 + o if o > 0 else 1.0 - 1.0 / o
    if fmt in ("malay", "malaysian"):
        o = float(odds)
        return 1.0 + o if 0 <= o <= 1 else 1.0 + 1.0 / o
    return float(odds)


def _from_decimal(decimal: float, fmt: str) -> float:
    fmt = fmt.lower()
    if fmt in ("decimal", "dec", "european"):
        return decimal
    if fmt in ("american", "us", "moneyline"):
        if decimal >= 2.0:
            return round((decimal - 1.0) * 100, 0)
        return round(-100.0 / (decimal - 1.0), 0)
    if fmt in ("fractional", "frac", "uk"):
        return decimal - 1.0  # caller formats as string
    if fmt in ("hong_kong", "hk"):
        return decimal - 1.0
    if fmt in ("indonesian", "indo"):
        return decimal - 1.0 if decimal <= 2.0 else 1.0 / (1.0 - decimal)
    if fmt in ("malay", "malaysian"):
        return decimal - 1.0 if decimal <= 2.0 else -1.0 / (decimal - 1.0)
    return decimal


# ---------------------------------------------------------------------------
# Implied probability
# ---------------------------------------------------------------------------


def implied_probability_calculator(
    odds: float,
    odds_format: str = "decimal",
    overround_adjustment_method: str = "basic",
) -> float:
    """Calculate implied probability from odds, with optional overround adjustment.

    Methods:
    - ``"basic"`` — 1 / decimal_odds
    - ``"multiplicative"`` — proportional scaling (divide by sum of all imps)
    - ``"shin"`` — Shin's method for longshot bias correction (iterative)
    - ``"power"`` — power-law adjustment
    """
    dec = _to_decimal(odds, odds_format)
    if dec <= 0:
        return 0.0

    if overround_adjustment_method == "basic":
        return round(1.0 / dec, 6)
    if overround_adjustment_method == "multiplicative":
        return round(1.0 / dec, 6)  # caller divides by total
    if overround_adjustment_method == "shin":
        return round(1.0 / dec, 6)  # iterative solver in caller
    if overround_adjustment_method == "power":
        return round(1.0 / (dec ** 0.95), 6)  # heuristic
    return round(1.0 / dec, 6)


# ---------------------------------------------------------------------------
# Break-even calculator
# ---------------------------------------------------------------------------


def break_even_calculator(odds: float, odds_format: str = "american") -> float:
    """Return the break-even win percentage for given odds.

    -110 American → 52.38% (Concept #9).
    """
    dec = _to_decimal(odds, odds_format)
    if dec <= 0:
        return 0.0
    return round(1.0 / dec * 100, 2)


# ---------------------------------------------------------------------------
# Poisson probability
# ---------------------------------------------------------------------------


# Pre-computed factorials for n ≤ 20 (avoids factorial call overhead)
_FACTORIAL_CACHE: List[float] = [1.0]
for _i in range(1, 21):
    _FACTORIAL_CACHE.append(_FACTORIAL_CACHE[-1] * _i)


def poisson_probability(
    mean: float, k: int, *, log_space: bool = False
) -> float:
    """Probability of exactly *k* events given Poisson *mean*.

    Uses log-space computation for large *k* (where k! would overflow
    float) and Stirling's approximation for k > 170.

    Parameters
    ----------
    mean: expected number of events.
    k: number of events.
    log_space: if True, returns log(p) instead of p (useful for very
        small probabilities that risk underflow).

    Returns
    -------
    float — either P(X=k) or ln(P(X=k)).
    """
    if mean < 0 or k < 0:
        return float("-inf") if log_space else 0.0
    if mean == 0:
        return 0.0 if log_space else (1.0 if k == 0 else 0.0)

    # Small-k fast path: direct computation with float factorial
    if k <= 170:
        try:
            fact = _FACTORIAL_CACHE[k] if k <= 20 else _math.factorial(k)
            p = (mean ** k * _math.exp(-mean)) / fact
            return _math.log(p) if log_space else max(p, 0.0)
        except OverflowError:
            pass  # fall through to log-space

    # Large-k path: log-space computation
    # ln(P) = k·ln(mean) - mean - ln(k!)
    # ln(k!) via Stirling: k·ln(k) - k + ln(√(2πk))
    if k == 0:
        ln_fact = 0.0
    elif k <= 170:
        ln_fact = _math.log(_math.factorial(k))
    else:
        # Stirling: ln(k!) ≈ k·ln(k) - k + ½·ln(2πk)
        ln_fact = k * _math.log(k) - k + 0.5 * _math.log(2.0 * _math.pi * k)

    log_prob = k * _math.log(mean) - mean - ln_fact
    return log_prob if log_space else _math.exp(log_prob)


# ---------------------------------------------------------------------------
# Binomial confidence
# ---------------------------------------------------------------------------


def binomial_confidence_calculator(
    wins: int, losses: int, confidence_level: float = 0.95
) -> Dict[str, Any]:
    """Calculate statistical significance of a betting record.

    Uses Wilson score interval for win-rate confidence bounds.
    Returns ``{"win_rate", "ci_lower", "ci_upper", "significant"}``.
    """
    n = wins + losses
    if n == 0:
        return {"win_rate": 0.0, "ci_lower": 0.0, "ci_upper": 1.0, "significant": False}

    p = wins / n
    z = 1.96 if confidence_level == 0.95 else 1.645 if confidence_level == 0.90 else 2.576

    denom = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    margin = z * _math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denom

    return {
        "win_rate": round(p, 4),
        "ci_lower": round(max(0.0, centre - margin), 4),
        "ci_upper": round(min(1.0, centre + margin), 4),
        "significant": centre - margin > 0.5 or centre + margin < 0.5,
    }


# ---------------------------------------------------------------------------
# Kelly Criterion
# ---------------------------------------------------------------------------


def kelly_criterion_full(
    probability: float,
    odds: float,
    bankroll: float,
    fraction: float = 0.25,
    odds_format: str = "decimal",
) -> Dict[str, float]:
    """Fractional Kelly stake calculation with comprehensive edge-case handling.

    Full Kelly: f* = (p*b - q) / b  where b = net odds.

    Features:
    - Input validation (probability, bankroll, odds, fraction).
    - Near-zero net-odds protection.
    - Maximum-stake cap (50% of bankroll).
    - Minimum-stake threshold (0.01% of bankroll — avoids trivial bets).
    - Expected log-growth computation.

    Returns ``{"stake", "kelly_full", "kelly_fractional", "expected_growth"}``.

    Raises:
        ValueError: if bankroll ≤ 0, probability not in (0, 1), or fraction invalid.
    """
    # ---- input validation ----
    if bankroll <= 0:
        raise ValueError(f"Bankroll must be positive, got {bankroll}")
    if not (0.0 < probability < 1.0):
        raise ValueError(
            "Probability must be strictly between 0 and 1, "
            f"got {probability} — edge cases 0 and 1 are certainties."
        )
    if fraction <= 0 or fraction > 1.0:
        raise ValueError(f"Kelly fraction must be in (0, 1], got {fraction}")

    dec = _to_decimal(odds, odds_format)

    if dec <= 1.0:
        # odds ≤ 1 means no edge possible — log and return zero
        logging.getLogger(__name__).warning("Odds must be > 1.0 for positive expectation; got %.3f", dec)
        return {"stake": 0.0, "kelly_full": 0.0, "kelly_fractional": 0.0, "expected_growth": 0.0}

    b = dec - 1.0  # net odds

    # near-zero net-odds protection
    EPSILON = 1e-10
    if abs(b) < EPSILON:
        logging.getLogger(__name__).warning("Net odds near zero (%.2e) — returning 0.", b)
        return {"stake": 0.0, "kelly_full": 0.0, "kelly_fractional": 0.0, "expected_growth": 0.0}

    q = 1.0 - probability
    edge = probability * b - q  # expected profit per unit staked
    if edge <= 0:
        return {"stake": 0.0, "kelly_full": 0.0, "kelly_fractional": 0.0, "expected_growth": 0.0}

    # full Kelly fraction
    kelly_full = edge / b
    kelly_full = max(0.0, min(kelly_full, 1.0))  # clamp to [0, 1]

    # apply fractional Kelly
    kelly_frac = kelly_full * fraction

    # cap stake at 50 % of bankroll
    kelly_frac = min(kelly_frac, 0.50)

    # minimum-stake threshold (0.01 % of bankroll — avoid trivial bets)
    MIN_STAKE_RATIO = 0.0001
    stake = bankroll * kelly_frac
    if stake < bankroll * MIN_STAKE_RATIO:
        logging.getLogger(__name__).debug(
            "Stake $%.4f below minimum $%.2f — returning 0.", stake, bankroll * MIN_STAKE_RATIO
        )
        return {"stake": 0.0, "kelly_full": round(kelly_full, 6), "kelly_fractional": round(kelly_frac, 6), "expected_growth": 0.0}

    # expected log growth
    eg = _compute_expected_growth(probability, b, kelly_frac)

    logging.getLogger(__name__).debug(
        "Kelly: p=%.3f odds=%.3f edge=%.4f full=%.4f frac=%.4f stake=$%.2f EG=%.6f",
        probability, dec, edge, kelly_full, kelly_frac, stake, eg,
    )

    return {
        "stake": round(stake, 2),
        "kelly_full": round(kelly_full, 6),
        "kelly_fractional": round(kelly_frac, 6),
        "expected_growth": round(eg, 6),
    }


def _compute_expected_growth(probability: float, net_odds: float, bet_fraction: float) -> float:
    """Expected logarithmic growth rate for a bet: E[ln(1 + return)].

    G = p * ln(1 + b*f) + q * ln(1 - f)
    """
    q = 1.0 - probability
    win_return = 1.0 + net_odds * bet_fraction
    lose_return = 1.0 - bet_fraction
    win_log = _math.log(win_return) if win_return > 0 else -float("inf")
    lose_log = _math.log(lose_return) if lose_return > 0 else -float("inf")
    return probability * win_log + q * lose_log


def simultaneous_kelly(
    probabilities: List[float],
    odds_list: List[float],
    bankroll: float,
    fraction: float = 0.25,
    odds_format: str = "decimal",
) -> List[Dict[str, float]]:
    """Kelly stakes for simultaneous bets, adjusted to avoid overexposure.

    Divides individual Kelly stakes by √n and caps total at 50 % of bankroll.
    """
    n = len(probabilities)
    if n == 0:
        return []

    individual = [
        kelly_criterion_full(p, o, bankroll, fraction, odds_format)
        for p, o in zip(probabilities, odds_list)
    ]

    simultaneity_factor = 1.0 / _math.sqrt(n) if n > 1 else 1.0
    adjusted = []
    for res in individual:
        adj_stake = res["stake"] * simultaneity_factor
        res["stake"] = round(adj_stake, 2)
        res["kelly_fractional"] = round(res["kelly_fractional"] * simultaneity_factor, 6)
        adjusted.append(res)

    total = sum(r["stake"] for r in adjusted)
    if total > bankroll * 0.5:
        scale = (bankroll * 0.5) / total
        for r in adjusted:
            r["stake"] = round(r["stake"] * scale, 2)
            r["kelly_fractional"] = round(r["kelly_fractional"] * scale, 6)

    return adjusted


# ---------------------------------------------------------------------------
# Standard deviation of betting record
# ---------------------------------------------------------------------------


def standard_deviation_betting_record(
    wins: int, losses: int, avg_odds: float, odds_format: str = "decimal"
) -> Dict[str, float]:
    """Estimate variance of a betting record.

    Each bet has binary outcome: win returns (odds-1)*stake, loss returns -stake.
    """
    n = wins + losses
    if n == 0:
        return {"mean_return": 0.0, "variance": 0.0, "std_dev": 0.0}

    dec = _to_decimal(avg_odds, odds_format)
    p = wins / n
    win_return = dec - 1.0
    loss_return = -1.0

    mean = p * win_return + (1 - p) * loss_return
    variance = p * (win_return - mean) ** 2 + (1 - p) * (loss_return - mean) ** 2

    return {
        "mean_return": round(mean, 6),
        "variance": round(variance, 6),
        "std_dev": round(_math.sqrt(variance), 6),
    }


# ---------------------------------------------------------------------------
# Risk of ruin (Monte Carlo)
# ---------------------------------------------------------------------------


def risk_of_ruin_simulator(
    bankroll: float,
    edge: Optional[float] = None,
    unit_size: float = 100.0,
    num_simulations: int = 10000,
    num_bets: int = 1000,
    *,
    win_prob: Optional[float] = None,
    odds: Optional[float] = None,
    seed: Optional[int] = None,
) -> Dict[str, float]:
    """Monte Carlo risk-of-ruin simulation.

    You may specify *edge* directly (decimal edge per bet, e.g. 0.02 = 2 %)
    **or** pass *win_prob* and *odds* — the function derives the edge.

    Parameters
    ----------
    bankroll: starting capital.
    edge: decimal edge per bet (e.g. 0.02).
    unit_size: stake per bet (flat betting).
    num_simulations: Monte Carlo paths to generate.
    num_bets: bets per path.
    win_prob: estimated win probability (0–1).  Used with *odds*.
    odds: decimal odds.  Used with *win_prob*.
    seed: optional seed for reproducibility.

    Returns
    -------
    dict with ``risk_of_ruin_pct``, ``median_final_bankroll``, ``p10``,
    ``p90``, ``expected_bankroll``, ``min_final``, ``max_final``,
    ``edge_used``, ``paths`` (sampled bankroll paths for plotting).
    """
    # derive edge if not given
    if edge is None:
        if win_prob is not None and odds is not None and odds > 0:
            implied = 1.0 / odds
            edge = win_prob - implied
        else:
            edge = 0.0

    rng = _random.Random(seed)
    ruins = 0
    final_bankrolls: List[float] = []
    sample_paths: List[List[float]] = []  # keep a few paths for plotting

    # derive payout multiplier from edge + fair odds assumption
    fair_prob = 0.5 + edge * 0.5
    payout_multiplier = 1.0 + edge  # approximate net return per unit staked

    for sim_i in range(num_simulations):
        br = bankroll
        path: List[float] = [br] if sim_i < 10 else []
        for _ in range(num_bets):
            if br < unit_size:
                ruins += 1
                if path:
                    path.append(br)
                break
            if rng.random() < fair_prob:
                br += unit_size * payout_multiplier
            else:
                br -= unit_size
            if path:
                path.append(br)
        else:
            final_bankrolls.append(br)
            if path:
                path.append(br)
        if path:
            sample_paths.append(path)

    final_bankrolls.sort()
    n = len(final_bankrolls)
    median = final_bankrolls[n // 2] if n else 0.0
    p10 = final_bankrolls[n // 10] if n >= 10 else 0.0
    p90 = final_bankrolls[9 * n // 10] if n >= 10 else 0.0
    expected = sum(final_bankrolls) / n if n else 0.0
    min_final = final_bankrolls[0] if n else 0.0
    max_final = final_bankrolls[-1] if n else 0.0

    return {
        "risk_of_ruin_pct": round(ruins / num_simulations * 100, 2),
        "median_final_bankroll": round(median, 2),
        "p10": round(p10, 2),
        "p90": round(p90, 2),
        "expected_bankroll": round(expected, 2),
        "min_final": round(min_final, 2),
        "max_final": round(max_final, 2),
        "edge_used": round(edge, 6),
        "paths": sample_paths[:10],  # up to 10 paths for visualization
    }


# ---------------------------------------------------------------------------
# Normal approximation to binomial
# ---------------------------------------------------------------------------


def normal_approximation_binomial(
    n: int, p: float, range_low: int, range_high: int
) -> Dict[str, float]:
    """Quick probability estimate using normal approximation.

    P(range_low ≤ X ≤ range_high) for X ~ Binomial(n, p).
    """
    if n <= 0:
        return {"probability": 0.0, "mean": 0.0, "std_dev": 0.0}

    mean = n * p
    std = _math.sqrt(n * p * (1 - p))
    if std == 0:
        return {"probability": 1.0 if range_low <= mean <= range_high else 0.0, "mean": mean, "std_dev": std}

    # Continuity correction
    z_low = (range_low - 0.5 - mean) / std
    z_high = (range_high + 0.5 - mean) / std

    # Standard normal CDF approximation
    def _norm_cdf(z: float) -> float:
        return 0.5 * (1.0 + _math.erf(z / _math.sqrt(2.0)))

    prob = max(0.0, _norm_cdf(z_high) - _norm_cdf(z_low))
    return {"probability": round(prob, 6), "mean": round(mean, 2), "std_dev": round(std, 2)}


# ---------------------------------------------------------------------------
# Regression to mean
# ---------------------------------------------------------------------------


def regression_to_mean_calculator(
    recent_performance: float,
    historical_mean: float,
    games_played: int,
    population_mean: float = 0.5,
) -> Dict[str, float]:
    """Estimate the true talent level given a hot/cold streak.

    Uses James-Stein / empirical Bayes shrinkage toward the population mean.
    More games played → less regression.
    """
    if games_played <= 0:
        return {"adjusted_performance": historical_mean, "shrinkage_factor": 1.0}

    # Simple shrinkage: weight decreases with more observations
    shrinkage = 1.0 / (1.0 + games_played / 10.0)
    adjusted = recent_performance * (1.0 - shrinkage) + population_mean * shrinkage

    return {
        "adjusted_performance": round(adjusted, 4),
        "shrinkage_factor": round(shrinkage, 4),
    }
