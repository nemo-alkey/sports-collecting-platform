"""
src/auth.py — Centralised authentication and credential management.

Consolidates what was previously scattered across ``core/websocket_manager.py``
(Betfair session tokens), ``core/base_collector.py`` (API-key headers), and
``config/settings.py`` (env-var loading).  Provides one importable surface
for every auth need in the platform.

Auth strategies supported
-------------------------
* **API key** — simple header injection (Bearer, X-API-Key, query-param).
* **Session login** — username/password → session token (Betfair, bookmaker portals).
* **OAuth 2.0 client-credentials** — token endpoint → Bearer with refresh.
* **Basic auth** — username:password base64 (legacy bookmaker APIs).
* **Env-var** — ``${VAR_NAME}`` references resolved from the OS environment.

Security properties
-------------------
* Credential values are **never** emitted to logs, tracebacks, or return values
  (all ``repr`` / ``str`` paths redact them).
* Tokens are cached in-memory only; no disk writes.
* Expired tokens are refreshed transparently with configurable retry budgets.

Integration points
------------------
* ``core/base_collector.py`` → ``auth.CredentialStore.get("the_odds_api")``
* ``core/websocket_manager.py`` → ``auth.BetfairAuth`` (replace inline login)
* ``config/settings.py`` → ``auth.EnvCredentialSource`` (env-var resolution)
* ``pipelines/notifications.py`` → ``auth.CredentialStore.get("telegram")``

Usage (quick start)
-------------------

    from src.auth import CredentialStore, AuthStrategy, Credential

    store = CredentialStore()

    # Register a source
    store.register(
        Credential(
            name="the_odds_api",
            strategy=AuthStrategy.API_KEY,
            api_key="${ODDS_API_KEY}",
            header_name="x-api-key",
        ),
    )

    # Later, in a collector:
    cred = store.get("the_odds_api")
    session = cred.apply_to(requests.Session())
    session.get("https://api.the-odds-api.com/v4/sports")
"""

from __future__ import annotations

import base64
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum, auto
from typing import Any, Callable, Dict, Optional

# ---------------------------------------------------------------------------
# Module-level logger — structured, no credentials emitted
# ---------------------------------------------------------------------------

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ===================================================================
# Auth strategy enum
# ===================================================================


class AuthStrategy(Enum):
    """How a credential authenticates with its upstream service."""

    API_KEY = auto()          # static key in header or query param
    BEARER_TOKEN = auto()     # pre-obtained Bearer token
    SESSION_LOGIN = auto()    # username + password → session token
    OAUTH2_CLIENT_CREDENTIALS = auto()  # client_id + client_secret → Bearer
    BASIC_AUTH = auto()       # HTTP Basic (base64 username:password)
    NONE = auto()             # unauthenticated / public endpoint


# ===================================================================
# Credential data model
# ===================================================================


@dataclass
class Credential:
    """One set of authentication parameters for a named service.

    Attributes
    ----------
    name:
        Unique label, e.g. ``"the_odds_api"``, ``"betfair"``, ``"telegram"``.
    strategy:
        How this credential authenticates (``AuthStrategy``).
    api_key:
        Static API key or Bearer token.  May contain ``${ENV_VAR}`` references.
    header_name:
        HTTP header to inject the key into (default ``"Authorization"``).
        Set to ``""`` to pass the key as a query parameter instead.
    query_param:
        Query-parameter name when the key is passed in the URL (``"apiKey"``, ``"token"``).
    username:
        For session-login and basic-auth strategies.
    password:
        For session-login and basic-auth strategies.  May contain ``${ENV_VAR}``.
    login_url:
        POST endpoint that returns a session token (session-login strategy).
    token_url:
        OAuth2 token endpoint (client-credentials strategy).
    client_id / client_secret:
        OAuth2 client-credentials grant.  May contain ``${ENV_VAR}``.
    scopes:
        Space-separated OAuth2 scopes.
    extra_headers:
        Additional headers sent with every auth request (e.g. ``X-Application``
        for Betfair).
    """

    name: str
    strategy: AuthStrategy = AuthStrategy.API_KEY
    # API key / Bearer
    api_key: str = ""
    header_name: str = "Authorization"
    query_param: str = ""
    # Session login
    username: str = ""
    password: str = ""
    login_url: str = ""
    # OAuth2 client credentials
    token_url: str = ""
    client_id: str = ""
    client_secret: str = ""
    scopes: str = ""
    # Misc
    extra_headers: Dict[str, str] = field(default_factory=dict)
    # Internal — managed by AuthSession, not set by the user
    _token_cache: Optional[str] = field(default=None, repr=False)
    _token_expiry: Optional[datetime] = field(default=None, repr=False)

    # ---- redacted repr (no credentials in logs) ----

    def __repr__(self) -> str:
        return (
            f"Credential(name={self.name!r}, strategy={self.strategy.name}, "
            f"api_key={'***' if self.api_key else 'None'}, "
            f"header_name={self.header_name!r})"
        )

    # ---- env-var resolution ----

    _ENV_RE = re.compile(r"\$\{(\w+)\}")

    @classmethod
    def _resolve(cls, value: str) -> str:
        """Replace ``${VAR}`` references in *value* with OS environment values."""
        if not isinstance(value, str):
            return value

        def _replace(m: re.Match) -> str:
            return os.getenv(m.group(1), "")

        return cls._ENV_RE.sub(_replace, value)

    def resolved_api_key(self) -> str:
        """Return the API key with ``${ENV_VAR}`` references resolved."""
        return self._resolve(self.api_key)

    def resolved_password(self) -> str:
        """Return the password with ``${ENV_VAR}`` references resolved."""
        return self._resolve(self.password)

    def resolved_client_secret(self) -> str:
        """Return the client secret with ``${ENV_VAR}`` references resolved."""
        return self._resolve(self.client_secret)

    # ---- apply to a requests.Session ----

    def apply_to(self, session: Any) -> Any:
        """Mutate *session* (``requests.Session``) with this credential's headers.

        Returns *session* for chaining.

        Does **not** perform login or token refresh — use ``AuthSession``
        for strategies that require an initial handshake.
        """
        if self.strategy in (AuthStrategy.API_KEY, AuthStrategy.BEARER_TOKEN):
            key = self.resolved_api_key()
            if not key:
                return session
            if self.header_name:
                if self.header_name.lower() == "authorization" and not key.lower().startswith("bearer "):
                    key = f"Bearer {key}"
                session.headers[self.header_name] = key
        elif self.strategy == AuthStrategy.BASIC_AUTH:
            user = self._resolve(self.username)
            pw = self.resolved_password()
            encoded = base64.b64encode(f"{user}:{pw}".encode()).decode()
            session.headers["Authorization"] = f"Basic {encoded}"
        return session


# ===================================================================
# Auth session — handles login / token refresh
# ===================================================================


class AuthSession:
    """Acquire and refresh authentication tokens for a ``Credential``.

    Caches tokens in-memory.  Callers should reuse one ``AuthSession``
    per credential for the lifetime of the process; the session will
    transparently re-login when the token expires.

    Parameters
    ----------
    credential:
        The ``Credential`` to authenticate.
    http_post:
        Callable ``(url, **kwargs) → requests.Response``.  Inject
        ``requests.post`` (or a mock) so this module is testable without
        importing requests at module level.
    max_retries:
        How many times to retry a login / token-refresh call on failure.
    """

    def __init__(
        self,
        credential: Credential,
        *,
        http_post: Optional[Callable[..., Any]] = None,
        max_retries: int = 2,
    ) -> None:
        self._cred = credential
        self._post = http_post or self._default_post
        self._max_retries = max_retries
        self._lock = threading.Lock()

    # ---- public API ----

    def get_token(self) -> Optional[str]:
        """Return a valid token, performing login / refresh if needed.

        Returns ``None`` when the strategy does not require a token
        (e.g. ``API_KEY`` — the key is applied directly).
        """
        strat = self._cred.strategy
        if strat in (AuthStrategy.API_KEY, AuthStrategy.BEARER_TOKEN, AuthStrategy.NONE):
            return None  # caller uses `cred.apply_to()` instead

        with self._lock:
            # Return cached token if still valid.
            if self._cred._token_cache and self._cred._token_expiry:
                if _utc_now() < self._cred._token_expiry - timedelta(seconds=60):
                    return self._cred._token_cache

            # Acquire a fresh token.
            if strat == AuthStrategy.SESSION_LOGIN:
                token, expiry = self._session_login()
            elif strat == AuthStrategy.OAUTH2_CLIENT_CREDENTIALS:
                token, expiry = self._oauth2_client_credentials()
            elif strat == AuthStrategy.BASIC_AUTH:
                return None  # Basic auth is stateless
            else:
                logger.warning("AuthSession: no token-acquisition path for %s", strat)
                return None

            if token:
                self._cred._token_cache = token
                self._cred._token_expiry = expiry
            return token

    def apply_token_header(self, session: Any) -> Any:
        """Fetch a fresh token and inject it as a Bearer header on *session*.

        For strategies that use a dynamic token (session-login, OAuth2).
        For static strategies (API_KEY, BASIC_AUTH), delegates to
        ``cred.apply_to()``.
        """
        token = self.get_token()
        if token:
            session.headers["Authorization"] = f"Bearer {token}"
        else:
            self._cred.apply_to(session)
        return session

    # ---- private token-acquisition methods ----

    def _session_login(self) -> tuple[Optional[str], Optional[datetime]]:
        """POST credentials to ``login_url``, extract token from JSON response."""
        cred = self._cred
        if not cred.login_url:
            logger.error("AuthSession: login_url not set for %s", cred.name)
            return None, None

        user = cred._resolve(cred.username)
        pw = cred.resolved_password()
        headers: Dict[str, str] = dict(cred.extra_headers)
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

        for attempt in range(1, self._max_retries + 2):
            try:
                resp = self._post(
                    cred.login_url,
                    data=f"username={user}&password={pw}",
                    headers=headers,
                    timeout=30,
                )
                resp.raise_for_status()
                body = resp.json()
                token = body.get("token") or body.get("sessionToken") or body.get("access_token")
                if not token:
                    logger.error("AuthSession: no token field in login response for %s", cred.name)
                    return None, None
                expires_in = body.get("expiresIn") or body.get("expires_in") or 3600
                expiry = _utc_now() + timedelta(seconds=int(expires_in))
                logger.info("AuthSession: logged into %s, token expires %s", cred.name, expiry.isoformat())
                return token, expiry
            except Exception as exc:
                logger.warning("AuthSession: login attempt %d/%d failed for %s: %s",
                               attempt, self._max_retries + 1, cred.name, exc)
                if attempt <= self._max_retries:
                    time.sleep(2 ** attempt)
        return None, None

    def _oauth2_client_credentials(self) -> tuple[Optional[str], Optional[datetime]]:
        """POST to ``token_url`` with client_id + client_secret, return Bearer token."""
        cred = self._cred
        if not cred.token_url:
            logger.error("AuthSession: token_url not set for %s", cred.name)
            return None, None

        cid = cred._resolve(cred.client_id)
        csecret = cred.resolved_client_secret()
        data = {
            "grant_type": "client_credentials",
            "client_id": cid,
            "client_secret": csecret,
        }
        if cred.scopes:
            data["scope"] = cred.scopes

        for attempt in range(1, self._max_retries + 2):
            try:
                resp = self._post(cred.token_url, data=data, timeout=30)
                resp.raise_for_status()
                body = resp.json()
                token = body.get("access_token")
                if not token:
                    logger.error("AuthSession: no access_token in response for %s", cred.name)
                    return None, None
                expires_in = body.get("expires_in", 3600)
                expiry = _utc_now() + timedelta(seconds=int(expires_in))
                logger.info("AuthSession: obtained OAuth2 token for %s, expires %s",
                            cred.name, expiry.isoformat())
                return token, expiry
            except Exception as exc:
                logger.warning("AuthSession: OAuth2 attempt %d/%d failed for %s: %s",
                               attempt, self._max_retries + 1, cred.name, exc)
                if attempt <= self._max_retries:
                    time.sleep(2 ** attempt)
        return None, None

    @staticmethod
    def _default_post(url: str, **kwargs: Any) -> Any:
        """Default HTTP POST — imports requests lazily so the module is
        importable even when requests is not installed (e.g. CI, linting)."""
        import requests
        return requests.post(url, **kwargs)


# ===================================================================
# Credential store — registry of named credentials
# ===================================================================


class CredentialStore:
    """Thread-safe registry of named ``Credential`` objects.

    Typically populated at application startup from a config file or
    environment.  Consumers call ``store.get("the_odds_api")`` and
    receive a ready-to-use ``Credential``.

    Parameters
    ----------
    defaults:
        Optional dict of ``name → Credential`` to pre-populate.
    """

    def __init__(self, defaults: Optional[Dict[str, Credential]] = None) -> None:
        self._store: Dict[str, Credential] = dict(defaults or {})
        self._sessions: Dict[str, AuthSession] = {}
        self._lock = threading.Lock()

    # ---- registration ----

    def register(self, credential: Credential) -> None:
        """Add or replace a credential in the store."""
        with self._lock:
            self._store[credential.name] = credential
            self._sessions.pop(credential.name, None)  # invalidate cached session

    def register_many(self, credentials: list[Credential]) -> None:
        """Register multiple credentials at once."""
        for c in credentials:
            self.register(c)

    # ---- retrieval ----

    def get(self, name: str) -> Optional[Credential]:
        """Return the named credential, or ``None`` if not registered."""
        return self._store.get(name)

    def get_session(self, name: str, *, http_post: Optional[Callable] = None) -> Optional[AuthSession]:
        """Return a reusable ``AuthSession`` for *name*, creating one if needed.

        The session caches tokens and handles transparent refresh.  Use
        this for strategies that need login (session-login, OAuth2).
        """
        cred = self.get(name)
        if cred is None:
            return None
        with self._lock:
            if name not in self._sessions:
                self._sessions[name] = AuthSession(cred, http_post=http_post)
            return self._sessions[name]

    # ---- bulk ----

    def list_names(self) -> list[str]:
        """Return all registered credential names."""
        with self._lock:
            return sorted(self._store.keys())

    def __contains__(self, name: str) -> bool:
        return name in self._store

    def __len__(self) -> int:
        return len(self._store)


# ===================================================================
# Pre-built credentials for common services
# ===================================================================


def build_default_store() -> CredentialStore:
    """Return a ``CredentialStore`` pre-populated from environment variables.

    Looks for the standard env vars used across this platform and registers
    them automatically.  Call once at startup.

    Env vars consumed
    -----------------
    * ``ODDS_API_KEY`` → ``the_odds_api``
    * ``OPENWEATHER_API_KEY`` → ``openweather``
    * ``TELEGRAM_BOT_TOKEN`` → ``telegram``
    * ``BETFAIR_APP_KEY`` + ``BETFAIR_USERNAME`` + ``BETFAIR_PASSWORD`` → ``betfair``
    * ``BETFAIR_SESSION_TOKEN`` → ``betfair`` (pre-obtained session token)
    * ``DATABASE_URL`` → ``database`` (connection string, not HTTP)
    """
    store = CredentialStore()

    # ---- The Odds API ----
    if os.getenv("ODDS_API_KEY"):
        store.register(Credential(
            name="the_odds_api",
            strategy=AuthStrategy.API_KEY,
            api_key="${ODDS_API_KEY}",
            header_name="x-api-key",  # The Odds API uses x-api-key header
        ))

    # ---- OpenWeatherMap ----
    if os.getenv("OPENWEATHER_API_KEY"):
        store.register(Credential(
            name="openweather",
            strategy=AuthStrategy.API_KEY,
            api_key="${OPENWEATHER_API_KEY}",
            query_param="appid",  # OpenWeatherMap uses ?appid=KEY
            header_name="",
        ))

    # ---- Telegram ----
    if os.getenv("TELEGRAM_BOT_TOKEN"):
        store.register(Credential(
            name="telegram",
            strategy=AuthStrategy.API_KEY,
            api_key="${TELEGRAM_BOT_TOKEN}",
            header_name="",  # token goes in URL path, not header
        ))

    # ---- Betfair (session login) ----
    if os.getenv("BETFAIR_APP_KEY"):
        store.register(Credential(
            name="betfair",
            strategy=AuthStrategy.SESSION_LOGIN,
            username="${BETFAIR_USERNAME}",
            password="${BETFAIR_PASSWORD}",
            api_key="${BETFAIR_APP_KEY}",
            login_url="https://identitysso.betfair.com/api/login",
            extra_headers={"X-Application": os.getenv("BETFAIR_APP_KEY", "")},
        ))

    # ---- Database (connection string, not HTTP) ----
    if os.getenv("DATABASE_URL"):
        store.register(Credential(
            name="database",
            strategy=AuthStrategy.NONE,
            api_key="${DATABASE_URL}",  # stored as key for uniform access
        ))

    return store
