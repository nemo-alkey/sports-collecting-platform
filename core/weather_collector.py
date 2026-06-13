"""
core/weather_collector.py — Weather & venue conditions for outdoor events.

Enhances Home‑Field Advantage (Concept #27) and totals models by
providing real‑time and forecast weather data for every outdoor venue.

Supports:
- OpenWeatherMap API (One Call 3.0).
- Scraping fallback for venue‑specific pages (MLB ballpark weather, etc.).
- Motorsports track temperature and surface conditions.
- Surface rating for horse racing (good / soft / heavy).
- Wind direction impact for baseball (blowing in / out).
- Historical weather backfill via OpenWeatherMap historical API.
- Classification helpers: racing_going, baseball_wind_impact, motorsport_track.

Integrates with: ``core/db_models.py`` (Event weather columns),
``pipelines/etl_schedule.py`` (1‑hour‑before‑event trigger).
"""

from __future__ import annotations

import json, logging, math, re, time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)

# ---------------------------------------------------------------------------
# Optional dependencies
# ---------------------------------------------------------------------------

try:
    import requests as _requests
except ImportError:
    _requests = None  # type: ignore

try:
    from bs4 import BeautifulSoup as _BeautifulSoup
except ImportError:
    _BeautifulSoup = None  # type: ignore


# ===================================================================
# Data models
# ===================================================================

@dataclass
class WeatherData:
    """Normalised weather observation or forecast for one venue."""
    venue: str
    timestamp: str                 # ISO‑8601
    temperature_c: Optional[float] = None
    wind_speed_kmh: Optional[float] = None
    wind_direction_deg: Optional[float] = None
    precipitation_mm: Optional[float] = None
    humidity_pct: Optional[float] = None
    conditions: str = ""           # "clear", "rain", "overcast", …
    track_temp_c: Optional[float] = None   # motorsports only
    surface: str = ""              # "dry", "damp", "wet" (motorsports) / "good", "soft", "heavy" (racing)
    raw: Dict[str, Any] = None     # type: ignore[assignment]

    def __post_init__(self):
        if self.raw is None:
            self.raw = {}


# ===================================================================
# Venue config loader
# ===================================================================

class VenueWeatherConfig:
    """Load and query venue‑to‑location mappings from ``venue_weather.yaml``."""

    def __init__(self, config_path: Optional[str] = None):
        if config_path is None:
            config_path = str(Path(__file__).resolve().parent.parent / "config" / "venue_weather.yaml")
        self._data = self._load(config_path)

    @staticmethod
    def _load(path: str) -> Dict[str, Any]:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return yaml.safe_load(fh) or {}
        except FileNotFoundError:
            logger.warning("Venue weather config not found: %s", path)
            return {}

    def get_coords(self, venue_name: str) -> Optional[Tuple[float, float]]:
        """Return (lat, lon) for *venue_name*."""
        v = self._match_venue(venue_name)
        if v and "lat" in v and "lon" in v:
            return (v["lat"], v["lon"])
        return None

    def get_city_id(self, venue_name: str) -> Optional[int]:
        v = self._match_venue(venue_name)
        return v.get("city_id") if v else None

    def get_scrape_url(self, venue_name: str) -> Optional[str]:
        v = self._match_venue(venue_name)
        return v.get("scrape_url") if v else None

    def _match_venue(self, name: str) -> Optional[Dict[str, Any]]:
        venues = self._data.get("venues", {})
        # exact match (case‑insensitive)
        for key, val in venues.items():
            if key.lower() == name.lower():
                return val
        # partial match
        for key, val in venues.items():
            if key.lower() in name.lower() or name.lower() in key.lower():
                return val
        logger.warning("Venue %r not found in venue_weather.yaml — weather skipped", name)
        return None

    def nearest_venue(self, name: str) -> Optional[str]:
        """Suggest the closest mapped venue by Levenshtein distance.

        Useful when a venue name has a minor spelling difference from
        the config key.  Returns the config key of the best match, or
        None if no venue is within a reasonable distance.
        """
        venues = self._data.get("venues", {})
        if not name or not venues:
            return None

        best_key = min(venues, key=lambda k: self._levenshtein(name.lower(), k.lower()), default=None)
        if best_key is None:
            return None
        dist = self._levenshtein(name.lower(), best_key.lower())
        if dist <= 5:
            logger.info("Venue %r → nearest match %r (distance=%d)", name, best_key, dist)
            return best_key
        return None

    @staticmethod
    def _levenshtein(a: str, b: str) -> int:
        n, m = len(a), len(b)
        if n == 0:
            return m
        if m == 0:
            return n
        d = [[0] * (m + 1) for _ in range(n + 1)]
        for i in range(n + 1):
            d[i][0] = i
        for j in range(m + 1):
            d[0][j] = j
        for i in range(1, n + 1):
            for j in range(1, m + 1):
                cost = 0 if a[i - 1] == b[j - 1] else 1
                d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
        return d[n][m]


# ===================================================================
# Weather collector
# ===================================================================

class WeatherCollector:
    """Fetch weather data for outdoor venues."""

    OPENWEATHER_URL = "https://api.openweathermap.org/data/3.0/onecall"
    OPENWEATHER_HISTORICAL = "https://api.openweathermap.org/data/3.0/onecall/timemachine"

    def __init__(
        self,
        api_key: str = "",
        *,
        venue_config_path: Optional[str] = None,
        session: Any = None,
    ):
        self.api_key = api_key
        self.venue_cfg = VenueWeatherConfig(venue_config_path)
        self.session = session
        self._last_api_call: float = 0.0
        self._rate_limit_s: float = 1.1  # OpenWeatherMap free tier: 60 calls/min

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def get_forecast(self, venue_name: str, target_time: Optional[datetime] = None) -> Optional[WeatherData]:
        """Fetch forecast for *venue_name* at *target_time* (default: now).

        Falls back to geocoding if the venue is not in the YAML config.
        """
        coords = self.venue_cfg.get_coords(venue_name)
        if coords is None:
            # fallback: try automated geocoding
            geocoder = VenueGeocoder()
            coords = geocoder.geocode(venue_name, "")
            if coords is None:
                logger.warning("No coordinates for venue %r — cannot fetch weather", venue_name)
                return None
            logger.info("Geocoded fallback for %r → (%.4f, %.4f)", venue_name, *coords)

        target = target_time or _utc_now()
        try:
            data = self._call_openweather(coords[0], coords[1], target)
            if data:
                return self._parse_owm_response(venue_name, data, target)
        except Exception:
            logger.exception("OpenWeatherMap call failed for %s", venue_name)

        # fallback: scrape venue‑specific page
        return self._scrape_fallback(venue_name)

    def get_historical(self, venue_name: str, dt: datetime) -> Optional[WeatherData]:
        """Retrieve past weather for a completed event."""
        coords = self.venue_cfg.get_coords(venue_name)
        if coords is None:
            return None

        try:
            data = self._call_openweather_historical(coords[0], coords[1], dt)
            if data:
                return self._parse_owm_response(venue_name, data, dt)
        except Exception:
            logger.exception("Historical weather call failed for %s", venue_name)

        return None

    def backfill_events(self, events: List[Any], *, store: bool = True) -> int:
        """Fetch historical weather for a list of Event ORM objects and persist."""
        count = 0
        for evt in events:
            venue = getattr(evt, "venue", "") or ""
            start = getattr(evt, "start_time", None)
            if not venue or not start:
                continue
            wd = self.get_historical(venue, start)
            if wd is None:
                continue
            if store and self.session is not None:
                self._apply_to_event(evt, wd)
            count += 1
        if store and self.session is not None:
            try:
                self.session.commit()
            except Exception:
                self.session.rollback()
        return count

    # ------------------------------------------------------------------
    # API calls
    # ------------------------------------------------------------------

    def _call_openweather(self, lat: float, lon: float, target: datetime) -> Optional[Dict]:
        if _requests is None:
            return None
        self._rate_limit()
        params = {
            "lat": lat, "lon": lon,
            "appid": self.api_key,
            "units": "metric",
            "exclude": "minutely,alerts",
        }
        resp = _requests.get(self.OPENWEATHER_URL, params=params, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def _call_openweather_historical(self, lat: float, lon: float, dt: datetime) -> Optional[Dict]:
        if _requests is None:
            return None
        self._rate_limit()
        unix_ts = int(dt.timestamp())
        params = {
            "lat": lat, "lon": lon,
            "dt": unix_ts,
            "appid": self.api_key,
            "units": "metric",
        }
        resp = _requests.get(self.OPENWEATHER_HISTORICAL, params=params, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def _rate_limit(self):
        elapsed = time.monotonic() - self._last_api_call
        if elapsed < self._rate_limit_s:
            time.sleep(self._rate_limit_s - elapsed)
        self._last_api_call = time.monotonic()

    # ------------------------------------------------------------------
    # response parsing
    # ------------------------------------------------------------------

    def _parse_owm_response(self, venue: str, data: Dict, dt: datetime) -> WeatherData:
        current = data.get("current", {})
        wd = WeatherData(
            venue=venue,
            timestamp=dt.isoformat(),
            temperature_c=current.get("temp"),
            wind_speed_kmh=round(current.get("wind_speed", 0) * 3.6, 1) if current.get("wind_speed") is not None else None,
            wind_direction_deg=current.get("wind_deg"),
            precipitation_mm=current.get("rain", {}).get("1h", 0) if isinstance(current.get("rain"), dict) else None,
            humidity_pct=current.get("humidity"),
            conditions=self._conditions_from_code(current.get("weather", [{}])[0].get("id", 800) if current.get("weather") else 800),
            raw=data,
        )
        return wd

    @staticmethod
    def _conditions_from_code(code: int) -> str:
        if code < 300:
            return "thunderstorm"
        if code < 400:
            return "drizzle"
        if code < 600:
            return "rain"
        if code < 700:
            return "snow"
        if code == 800:
            return "clear"
        return "clouds"

    # ------------------------------------------------------------------
    # scraping fallback
    # ------------------------------------------------------------------

    def _scrape_fallback(self, venue_name: str) -> Optional[WeatherData]:
        url = self.venue_cfg.get_scrape_url(venue_name)
        if url is None or _requests is None or _BeautifulSoup is None:
            return None

        try:
            resp = _requests.get(url, timeout=15)
            soup = _BeautifulSoup(resp.content, "html.parser")
        except Exception:
            return None

        return WeatherData(
            venue=venue_name,
            timestamp=_utc_now().isoformat(),
            temperature_c=self._parse_temp(soup),
            wind_speed_kmh=self._parse_wind(soup),
            conditions="scraped",
            raw={"source_url": url},
        )

    def _parse_temp(self, soup: Any) -> Optional[float]:
        # try common patterns
        for sel in ("[data-testid='temperature']", ".temp", ".temperature", ".weather-temp"):
            el = soup.select_one(sel)
            if el:
                text = el.get_text(strip=True)
                m = re.search(r"([\d.]+)", text)
                if m:
                    return float(m.group(1))
        return None

    def _parse_wind(self, soup: Any) -> Optional[float]:
        for sel in ("[data-testid='wind-speed']", ".wind", ".wind-speed"):
            el = soup.select_one(sel)
            if el:
                text = el.get_text(strip=True)
                m = re.search(r"([\d.]+)", text)
                if m:
                    return float(m.group(1))
        return None

    # ------------------------------------------------------------------
    # DB update
    # ------------------------------------------------------------------

    def _apply_to_event(self, event_orm: Any, wd: WeatherData):
        """Write weather data onto an Event ORM object."""
        event_orm.temperature = wd.temperature_c
        event_orm.wind_speed = wd.wind_speed_kmh
        event_orm.wind_direction = wd.wind_direction_deg
        event_orm.precipitation = wd.precipitation_mm
        event_orm.conditions = wd.conditions


# ===================================================================
# Classification helpers
# ===================================================================

class WeatherClassifier:
    """Sport‑specific weather condition interpretation."""

    @staticmethod
    def racing_going(rainfall_mm: float) -> str:
        """Classify horse‑racing going from recent rainfall."""
        if rainfall_mm < 0.5:
            return "good"
        if rainfall_mm < 5:
            return "good to soft"
        if rainfall_mm < 15:
            return "soft"
        return "heavy"

    @staticmethod
    def baseball_wind_impact(wind_direction: float, venue_name: str) -> str:
        """Estimate whether wind is blowing in or out based on park orientation.

        Simplified model — assumes parks face NE.
        """
        # 0°=N, 90°=E, 180°=S, 270°=W
        if wind_direction is None:
            return "neutral"
        # rough heuristic: wind between 135° and 225° is "blowing out"
        if 135 <= wind_direction <= 225:
            return "blowing_out"
        if 315 <= wind_direction <= 360 or 0 <= wind_direction <= 45:
            return "blowing_in"
        return "cross_wind"

    @staticmethod
    def motorsport_track(precip: float, temp: float) -> Dict[str, str]:
        """Return track surface conditions for motorsports."""
        surface = "dry" if precip is None or precip < 0.2 else "damp" if precip < 2.0 else "wet"
        tire_temp = "cold" if temp and temp < 10 else "normal" if temp and temp < 30 else "hot"
        return {"surface": surface, "tire_temp": tire_temp}


# ===================================================================
# Automated geocoding — fill missing venue coordinates at runtime
# ===================================================================

class VenueGeocoder:
    """Resolve venue names → (lat, lon) using OpenStreetMap Nominatim.

    Results are cached locally in ``data/venue_geocode_cache.json`` so
    repeated lookups are instantaneous.

    Parameters
    ----------
    cache_path: path to the JSON cache file.  Defaults to
        ``{project_root}/data/venue_geocode_cache.json``.
    user_agent: passed to Nominatim (required by OSM ToS).
    """

    _NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

    def __init__(
        self,
        cache_path: Optional[str] = None,
        user_agent: str = "SportsCollector/2.0",
    ):
        if cache_path is None:
            cache_path = str(
                Path(__file__).resolve().parent.parent / "data" / "venue_geocode_cache.json"
            )
        self._cache_path = Path(cache_path)
        self._ua = user_agent
        self._cache: Dict[str, Tuple[float, float]] = self._load_cache()

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def geocode(self, venue_name: str, country: str = "") -> Optional[Tuple[float, float]]:
        """Return (lat, lon) for *venue_name*, using cache first.

        *country* (e.g. "US", "AU", "MX") narrows the search.
        """
        key = f"{venue_name.lower().strip()}|{country.lower().strip()}"
        if key in self._cache:
            return self._cache[key]

        coords = self._geocode_nominatim(venue_name, country)
        if coords is not None:
            self._cache[key] = coords
            self._save_cache()
        return coords

    def resolve(self, venue_name: str, country: str = "") -> Optional[Tuple[float, float]]:
        """Alias for geocode — returns (lat, lon) or None."""
        return self.geocode(venue_name, country)

    # ------------------------------------------------------------------
    # Nominatim call
    # ------------------------------------------------------------------

    def _geocode_nominatim(self, venue: str, country: str) -> Optional[Tuple[float, float]]:
        try:
            import requests as _requests
        except ImportError:
            return None

        params: Dict[str, Any] = {
            "q": f"{venue}, {country}" if country else venue,
            "format": "json",
            "limit": 1,
        }
        try:
            resp = _requests.get(
                self._NOMINATIM_URL,
                params=params,
                headers={"User-Agent": self._ua},
                timeout=10,
            )
            resp.raise_for_status()
            results = resp.json()
            if results:
                lat = float(results[0]["lat"])
                lon = float(results[0]["lon"])
                logger.info("Geocoded %r (%s) → (%.4f, %.4f)", venue, country, lat, lon)
                return (lat, lon)
        except Exception:
            logger.debug("Nominatim geocode failed for %r (%s)", venue, country)
        return None

    # ------------------------------------------------------------------
    # cache management
    # ------------------------------------------------------------------

    def _load_cache(self) -> Dict[str, Tuple[float, float]]:
        if self._cache_path.exists():
            try:
                with open(self._cache_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                    return {k: (float(v[0]), float(v[1])) for k, v in raw.items()}
            except Exception:
                pass
        return {}

    def _save_cache(self):
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._cache_path, "w", encoding="utf-8") as f:
            json.dump({k: list(v) for k, v in self._cache.items()}, f, indent=2)

    # ------------------------------------------------------------------
    # nearest station helper
    # ------------------------------------------------------------------

    @staticmethod
    def nearest_weather_station(
        lat: float, lon: float, candidates: List[Tuple[str, float, float]]
    ) -> Optional[Tuple[str, float, float]]:
        """From a list of ``(name, lat, lon)`` tuples, return the closest
        by Haversine distance."""
        if not candidates:
            return None
        return min(candidates, key=lambda c: VenueGeocoder._haversine(lat, lon, c[1], c[2]))

    @staticmethod
    def _haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        import math
        R = 6371.0
        phi1, phi2 = math.radians(lat1), math.radians(lat2)
        dphi = math.radians(lat2 - lat1)
        dlam = math.radians(lon2 - lon1)
        a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
        return R * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
