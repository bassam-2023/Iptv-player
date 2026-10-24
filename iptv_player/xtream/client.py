"""Xtream Codes ``player_api.php`` client.

Exposes a clean provider interface — :meth:`XtreamClient.get_categories`,
:meth:`XtreamClient.get_streams`, :meth:`XtreamClient.build_url` — so a future
VOD/series provider can implement the same shape.

Credentials are never logged and never appear in an exception message: request
failures are classified into short, user-facing :class:`XtreamError`
subclasses instead of echoing ``requests``' own text (which embeds the full
``?username=…&password=…`` URL). The configured ``host`` should be the panel
base (``http://HOST:PORT``); a missing scheme defaults to ``http://`` and a
pasted ``/player_api.php`` (or query string) is dropped.
"""

from __future__ import annotations

import base64
import logging
import os
import re
from typing import Any
from urllib.parse import quote, urlsplit

import requests
from requests.adapters import HTTPAdapter
from requests.sessions import merge_setting
from requests.utils import get_environ_proxies
from urllib3.util.retry import Retry

from .models import Category, Episode, Movie, Programme, Series, Stream

log = logging.getLogger(__name__)


class XtreamError(Exception):
    """Base error for any Xtream API failure (network, HTTP, bad payload).

    ``str(exc)`` is always safe to show the user (no URL, no credentials).
    """


class AuthError(XtreamError):
    """Authentication failed — wrong credentials or rejected login."""


class AccountInactiveError(AuthError):
    """The account authenticated but is expired / disabled / banned.

    The credentials are fine; renewing with the provider is the fix, so UI
    should NOT answer this with a re-enter-your-password form.
    """


class ProviderUnreachableError(XtreamError):
    """No usable answer from the panel: DNS, refused, timeout, TLS, bad URL."""


class ProviderServerError(XtreamError):
    """The panel answered with an HTTP error status (5xx, 403, 404 …)."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class TooManyConnectionsError(ProviderServerError):
    """The panel refused because the account's connection limit is in use
    (HTTP 429 / 509 / 512, depending on the panel software)."""


# Account statuses Xtream panels report in user_info["status"].
_OK_STATUSES = {"active", "1", "trial"}

# Paths users paste along with the panel address (from the provider's email or
# an M3U link); everything from one of these onwards is dropped.
_PASTED_PATHS = ("/player_api.php", "/panel_api.php", "/get.php", "/xmltv.php", "/c")

# Connection-limit statuses: 429 is standard, 509/512 are what some Xtream/XUI
# builds send when max_connections is exhausted.
_OVER_LIMIT_STATUSES = (429, 509, 512)

# Credential-bearing URL fragments, for scrubbing anything that goes to a log.
_SECRET_QUERY_RE = re.compile(r"(?i)((?:username|user|password|pass|pwd)=)[^&\s'\"<>]+")
_SECRET_PATH_RE = re.compile(
    r"(?i)(/(?:live|movie|series|timeshift)/)[^/\s'\"<>]+/[^/\s'\"<>]+/"
)


def redact(text: object) -> str:
    """Return ``text`` with Xtream credentials masked.

    Covers the API query form (``password=…``) and the stream-URL path form
    (``/live/<user>/<pass>/123.ts``). Safe to call on any log line.
    """
    s = str(text)
    s = _SECRET_QUERY_RE.sub(r"\1***", s)
    return _SECRET_PATH_RE.sub(r"\1***/***/", s)


def error_summary(exc: BaseException) -> tuple[str, str]:
    """``(headline, detail)`` for showing any client failure to the user.

    The headline names the *kind* of problem (so "your other device is
    watching" never reads as "the server is down"); the detail is the
    XtreamError's own user-facing text. Non-Xtream exceptions get a generic
    detail — their text may embed a URL, so it is only ever redacted + logged.
    """
    if isinstance(exc, TooManyConnectionsError):
        headline = "Connection limit reached"
    elif isinstance(exc, AccountInactiveError):
        headline = "Subscription not active"
    elif isinstance(exc, AuthError):
        headline = "Sign-in rejected"
    elif isinstance(exc, ProviderServerError):
        headline = "The provider has a problem"
    elif isinstance(exc, ProviderUnreachableError):
        headline = "Can't reach the provider"
    elif isinstance(exc, XtreamError):
        headline = "Unexpected answer from the provider"
    else:
        log.debug("Unclassified client error: %s", redact(repr(exc)))
        return "Something went wrong", "An unexpected error occurred. Please try again."
    return headline, str(exc)


def make_session() -> requests.Session:
    """Public alias of the tuned Session factory (for other HTTP users, e.g.
    the logo/poster downloader)."""
    return _make_session()


class _EnvMemoSession(requests.Session):
    """A Session that looks at the environment once per destination.

    ``requests`` re-reads the proxy setup on EVERY request (trust_env):
    ``getproxies()`` / ``proxy_bypass()`` query the Windows registry each
    time — ~7 ms per call, so a poster grid paid ~0.85 s of worker-thread
    Python (holding the GIL against the GUI thread) just on that. The
    environment doesn't change while the app runs, so the answer is
    memoized per (scheme, host, port, no_proxy). Same semantics as
    ``Session.merge_environment_settings`` otherwise: system/env proxies,
    NO_PROXY bypass, REQUESTS_CA_BUNDLE / CURL_CA_BUNDLE, then the
    session's own settings merged on top."""

    _MEMO_MAX = 256  # distinct logo/poster hosts kept (cleared when full)

    def __init__(self) -> None:
        super().__init__()
        self._env_proxies: dict[tuple, dict[str, str]] = {}

    def merge_environment_settings(self, url, proxies, stream, verify, cert):  # noqa: D102
        if not self.trust_env:
            return super().merge_environment_settings(url, proxies, stream, verify, cert)
        no_proxy = proxies.get("no_proxy") if proxies is not None else None
        try:
            parts = urlsplit(url)
            key = (parts.scheme, parts.hostname, parts.port, no_proxy)
        except ValueError:  # malformed port etc.: requests' own path reports it
            return super().merge_environment_settings(url, proxies, stream, verify, cert)
        env = self._env_proxies.get(key)
        if env is None:
            env = get_environ_proxies(url, no_proxy=no_proxy)
            # Worker threads share the session: a race only computes twice.
            if len(self._env_proxies) >= self._MEMO_MAX:
                self._env_proxies.clear()
            self._env_proxies[key] = env
        if proxies is not None:
            for k, v in env.items():
                proxies.setdefault(k, v)
        if verify is True or verify is None:
            verify = (
                os.environ.get("REQUESTS_CA_BUNDLE")
                or os.environ.get("CURL_CA_BUNDLE")
                or verify
            )
        return {
            "proxies": merge_setting(proxies, self.proxies),
            "stream": merge_setting(stream, self.stream),
            "verify": merge_setting(verify, self.verify),
            "cert": merge_setting(cert, self.cert),
        }


def _make_session() -> requests.Session:
    """A Session with bounded retries and a connection pool sized for the app.

    * Retries: only for failures that are safe and likely to heal on their
      own — connection errors (refused / reset / DNS blip / connect timeout)
      and 502/503/504 from the panel's reverse proxy. Every call here is an
      idempotent GET. Read timeouts are NOT retried (that would multiply an
      already long wait) and 4xx is never retried.
    * Pool: the EPG rows, category loads and VOD pages fan out on the worker
      pool, so allow ~32 kept-alive connections per host instead of urllib3's
      default 10 (beyond which extra connections are opened and thrown away).
    * Environment (proxies / CA bundle) is resolved once per destination,
      not per request (see _EnvMemoSession).
    """
    retry = Retry(
        total=3,
        connect=1,
        read=False,  # re-raise as-is so requests maps it to ReadTimeout (0 -> ConnectionError)
        status=2,
        other=0,
        backoff_factor=0.4,
        status_forcelist=(502, 503, 504),
        allowed_methods=frozenset({"GET", "HEAD"}),
        raise_on_status=False,  # hand back the last response; _api classifies it
        respect_retry_after_header=False,  # a 503 "Retry-After: 600" must not stall us
    )
    session = _EnvMemoSession()
    adapter = HTTPAdapter(pool_connections=4, pool_maxsize=32, max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


class XtreamClient:
    """Thin, dependency-light wrapper over the Xtream JSON API.

    The instance is cheap to create; all methods do blocking HTTP, so call them
    off the GUI thread (see :mod:`iptv_player.ui.workers`). Call :meth:`close`
    when the client is discarded (profile switch / shutdown).
    """

    # Seconds to wait for the TCP/TLS connect; ``timeout`` is the read timeout.
    CONNECT_TIMEOUT = 5.0

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        timeout: float = 15.0,
        session: requests.Session | None = None,
        connect_timeout: float | None = None,
    ) -> None:
        self.host = self._normalize_host(host)
        self.username = username
        self.password = password
        self.timeout = timeout
        self.connect_timeout = min(
            connect_timeout if connect_timeout is not None else self.CONNECT_TIMEOUT,
            timeout,
        )
        self._session = session or _make_session()
        # A real-ish UA avoids some panels rejecting "python-requests".
        self._session.headers.setdefault(
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) IPTVPlayer/1.0",
        )
        # category_id -> category_name caches, populated by the get_*_categories().
        self._category_names: dict[str, str] = {}
        self._vod_category_names: dict[str, str] = {}
        self._series_category_names: dict[str, str] = {}

    def close(self) -> None:
        """Release pooled connections. The client must not be used afterwards
        (in-flight calls on worker threads simply fail as a network error)."""
        try:
            self._session.close()
        except Exception:  # pragma: no cover - best effort
            log.debug("Session close failed.", exc_info=True)

    # ------------------------------------------------------------------ #
    # URL helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _normalize_host(host: str) -> str:
        """Turn whatever the user pasted into a ``scheme://host[:port][/path]`` base.

        * trims whitespace, a query string / fragment, trailing slashes and
          pasted API paths (``/player_api.php``, ``/get.php`` …), repeatedly —
          so ``http://h/player_api.php/`` and ``h:8080/get.php?x=1`` both work;
        * adds ``http://`` when no scheme was given (``panel.tv:8080``) —
          Xtream panels are overwhelmingly plain HTTP on a custom port;
        * lower-cases the scheme and host (paths are left alone).
        """
        h = (host or "").strip()
        if not h:
            return ""
        h = h.split("#", 1)[0].split("?", 1)[0].strip()
        if "://" not in h:
            h = "http://" + h.lstrip("/")
        changed = True
        while changed:
            changed = False
            h = h.rstrip("/")
            lower = h.lower()
            for suffix in _PASTED_PATHS:
                if lower.endswith(suffix) and not lower.endswith(":/" + suffix):
                    h = h[: -len(suffix)]
                    changed = True
                    break
        scheme, _, rest = h.partition("://")
        netloc, slash, path = rest.partition("/")
        return f"{scheme.lower()}://{netloc.lower()}{slash}{path}".rstrip("/")

    @staticmethod
    def host_problem(host: str) -> str | None:
        """Why ``host`` can't be a panel address (a short hint), or None if it
        looks usable. Checked before any request so the login form can show a
        field-level hint instead of a network error."""
        norm = XtreamClient._normalize_host(host)
        if not norm:
            return "Enter the server address, e.g. http://panel.example.com:8080"
        try:
            parts = urlsplit(norm)
            port = parts.port  # raises ValueError on a non-numeric/out-of-range port
        except ValueError:
            return "The port in the server address isn't a valid number."
        if parts.scheme not in ("http", "https"):
            return "The server address must start with http:// or https://"
        if not parts.hostname or " " in parts.netloc:
            return "That doesn't look like a server address — e.g. http://panel.example.com:8080"
        if port == 0:
            return "The port in the server address isn't a valid number."
        return None

    @property
    def display_host(self) -> str:
        """``host[:port]`` without the scheme — for messages and titles."""
        return self.host.split("://", 1)[-1].strip("/") or self.host

    def _classify(self, exc: requests.RequestException) -> XtreamError:
        """Map a requests failure to a clean, credential-free XtreamError."""
        where = self.display_host
        if isinstance(exc, (requests.exceptions.MissingSchema,
                            requests.exceptions.InvalidSchema,
                            requests.exceptions.InvalidURL)):
            return ProviderUnreachableError(
                f"'{where}' isn't a valid server address — it should look like "
                "http://panel.example.com:8080"
            )
        if isinstance(exc, requests.exceptions.SSLError):
            return ProviderUnreachableError(
                f"Couldn't make a secure connection to {where}. "
                "If your provider gave you an http:// address, use that instead."
            )
        if isinstance(exc, requests.exceptions.ConnectTimeout):
            return ProviderUnreachableError(
                f"Timed out connecting to {where} — the server may be down, "
                "or the address/port may be wrong."
            )
        if isinstance(exc, requests.exceptions.ReadTimeout):
            return ProviderUnreachableError(
                f"{where} connected but didn't answer in time — the provider "
                "may be overloaded. Try again in a moment."
            )
        if isinstance(exc, requests.exceptions.ConnectionError):
            detail = repr(exc)
            if ("NameResolution" in detail or "getaddrinfo" in detail
                    or "Name or service not known" in detail):
                return ProviderUnreachableError(
                    f"Couldn't find the server '{where}' — check the address "
                    "and your internet connection."
                )
            if "refused" in detail.lower():
                return ProviderUnreachableError(
                    f"{where} refused the connection — check the port, or the "
                    "server may be down."
                )
            return ProviderUnreachableError(
                f"Couldn't connect to {where} — check your internet connection, "
                "or the server may be down."
            )
        return ProviderUnreachableError(f"Couldn't talk to {where} ({type(exc).__name__}).")

    def _status_error(self, status: int) -> XtreamError:
        """Map an HTTP error status to a typed, user-facing error."""
        where = self.display_host
        if status == 401:
            return AuthError("The provider rejected the username or password.")
        if status in _OVER_LIMIT_STATUSES:
            return TooManyConnectionsError(
                "Your account's connection limit is in use — stop playback on "
                "your other devices, then try again.",
                status,
            )
        if status == 403:
            return ProviderServerError(
                f"{where} refused access (HTTP 403) — the account may be "
                "blocked, or the provider is blocking this connection.",
                status,
            )
        if status == 404:
            return ProviderServerError(
                f"{where} has no IPTV panel at that address (HTTP 404) — "
                "check the host and port.",
                status,
            )
        if status >= 500:
            return ProviderServerError(
                f"The provider's server is having trouble (HTTP {status}). "
                "Try again in a minute.",
                status,
            )
        return ProviderServerError(f"The provider returned HTTP {status}.", status)

    def _api(
        self,
        params: dict[str, Any] | None = None,
        timeout: tuple[float, float] | None = None,
    ) -> Any:
        """GET player_api.php with auth params merged in; return parsed JSON.

        ``timeout`` overrides the client's ``(connect, read)`` timeouts for
        this one call (e.g. a quick startup probe)."""
        url = f"{self.host}/player_api.php"
        query: dict[str, Any] = {
            "username": self.username,
            "password": self.password,
        }
        if params:
            query.update(params)
        action = (params or {}).get("action", "auth")
        try:
            resp = self._session.get(
                url,
                params=query,
                timeout=timeout or (self.connect_timeout, self.timeout),
            )
        except requests.RequestException as exc:
            # requests' own text embeds the full URL (credentials included),
            # so it only goes to the debug log, scrubbed, and is not chained.
            log.debug("API %s failed: %s", action, redact(exc))
            raise self._classify(exc) from None
        if resp.status_code >= 400:
            log.debug("API %s returned HTTP %s.", action, resp.status_code)
            raise self._status_error(resp.status_code)
        try:
            return resp.json()
        except ValueError:
            raise XtreamError(
                f"{self.display_host} didn't answer like an IPTV panel "
                f"(HTTP {resp.status_code}, not JSON) — check the host address."
            ) from None

    # ------------------------------------------------------------------ #
    # Public provider interface
    # ------------------------------------------------------------------ #
    def authenticate(self, timeout: tuple[float, float] | None = None) -> dict[str, Any]:
        """Validate the login. Returns ``user_info`` on success.

        Raises :class:`AuthError` if ``auth != 1``,
        :class:`AccountInactiveError` if the account is expired/disabled, and
        another :class:`XtreamError` subclass if the panel can't be reached.
        ``timeout`` is an optional ``(connect, read)`` override.
        """
        data = self._api(timeout=timeout)
        if not isinstance(data, dict):
            # Several panels answer a bad login with ``[]`` / ``null``.
            raise AuthError(
                "The provider didn't accept this login — check the username and password."
            )

        info = data.get("user_info") or {}
        raw_status = str(info.get("status") or "").strip()
        status = raw_status.lower()
        # Some panels send auth=0 together with status=Expired/Disabled; the
        # status is the more specific answer, so check it first.
        if status and status not in _OK_STATUSES and info.get("auth") is not None:
            raise AccountInactiveError(self._inactive_message(raw_status))
        if str(info.get("auth")) != "1":
            msg = str(info.get("message") or "").strip()
            raise AuthError(
                msg or "The provider rejected the username or password."
            )

        log.info(
            "Auth OK (status=%s, max_connections=%s, exp_date=%s).",
            info.get("status"),
            info.get("max_connections"),
            info.get("exp_date"),
        )
        return info

    @staticmethod
    def _inactive_message(status: str) -> str:
        """User-facing text for a non-active account status."""
        return (
            f"Your IPTV subscription is {status.lower()}. Your username and "
            "password are fine — contact your provider to renew or re-enable it."
        )

    def get_categories(self) -> list[Category]:
        """Return live-TV categories and cache id->name for stream stamping."""
        data = self._api({"action": "get_live_categories"})
        categories = self._parse_categories(data, self._category_names)
        log.info("Fetched %d live categories.", len(categories))
        return categories

    def get_streams(self, category_id: str | None = None) -> list[Stream]:
        """Return live streams, optionally filtered to one category.

        ``category_id`` may be ``None`` / ``""`` / ``"all"`` to fetch every
        live stream (can be large).
        """
        params: dict[str, Any] = {"action": "get_live_streams"}
        if category_id not in (None, "", "all"):
            params["category_id"] = category_id

        data = self._api(params)
        streams: list[Stream] = []
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                try:
                    sid = int(item.get("stream_id"))
                except (TypeError, ValueError):
                    continue
                raw_cat = str(item.get("category_id") or "")
                streams.append(
                    Stream(
                        id=sid,
                        name=str(item.get("name") or f"Channel {sid}").strip(),
                        category=self._category_names.get(raw_cat, raw_cat),
                        icon=(item.get("stream_icon") or None),
                        epg_id=(str(item["epg_channel_id"]) if item.get("epg_channel_id") else None),
                        kind="live",
                        num=self._safe_int(item.get("num")),
                        category_id=raw_cat or None,
                    )
                )
        log.info(
            "Fetched %d live streams%s.",
            len(streams),
            f" for category {category_id}" if category_id else "",
        )
        return streams

    def get_short_epg(self, stream_id: int, limit: int = 4) -> list[dict[str, Any]]:
        """Return now/next EPG entries for a stream (optional feature)."""
        data = self._api(
            {"action": "get_short_epg", "stream_id": stream_id, "limit": limit}
        )
        if isinstance(data, dict):
            listings = data.get("epg_listings")
            if isinstance(listings, list):
                return listings
        return []

    def get_simple_data_table(self, stream_id: int) -> list[Programme]:
        """Full EPG timeline for a live channel (decoded + sorted by start)."""
        data = self._api(
            {"action": "get_simple_data_table", "stream_id": stream_id}
        )
        listings = data.get("epg_listings") if isinstance(data, dict) else None
        out: list[Programme] = []
        if isinstance(listings, list):
            for item in listings:
                if not isinstance(item, dict):
                    continue
                start = self._safe_int(item.get("start_timestamp"))
                end = self._safe_int(item.get("stop_timestamp"))
                if start is None or end is None:
                    continue
                out.append(
                    Programme(
                        title=self._decode_epg(item.get("title")) or "—",
                        start=start,
                        end=end,
                        description=self._decode_epg(item.get("description")),
                    )
                )
        out.sort(key=lambda p: p.start)
        return out

    # ---- VOD (movies) ------------------------------------------------- #
    def get_vod_categories(self) -> list[Category]:
        """Movie categories (caches id->name for stamping)."""
        data = self._api({"action": "get_vod_categories"})
        cats = self._parse_categories(data, self._vod_category_names)
        log.info("Fetched %d VOD categories.", len(cats))
        return cats

    def get_vod_streams(self, category_id: str | None = None) -> list[Movie]:
        """Movies, optionally filtered to one category."""
        params: dict[str, Any] = {"action": "get_vod_streams"}
        if category_id not in (None, "", "all"):
            params["category_id"] = category_id
        data = self._api(params)
        movies: list[Movie] = []
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                vid = self._safe_int(item.get("stream_id"))
                if vid is None:
                    continue
                raw_cat = str(item.get("category_id") or "")
                movies.append(
                    Movie(
                        id=vid,
                        name=str(item.get("name") or f"Movie {vid}").strip(),
                        category=self._vod_category_names.get(raw_cat, raw_cat),
                        icon=(item.get("stream_icon") or None),
                        category_id=raw_cat or None,
                        rating=self._safe_float(item.get("rating")),
                        year=self._year_of(item),
                        added=self._safe_int(item.get("added")),
                        container=(item.get("container_extension") or None),
                    )
                )
        log.info("Fetched %d movies.", len(movies))
        return movies

    def get_vod_info(self, vod_id: int) -> dict[str, Any]:
        """Full detail for one movie (raw ``info`` + ``movie_data``)."""
        data = self._api({"action": "get_vod_info", "vod_id": vod_id})
        return data if isinstance(data, dict) else {}

    # ---- Series ------------------------------------------------------- #
    def get_series_categories(self) -> list[Category]:
        """Series categories (caches id->name)."""
        data = self._api({"action": "get_series_categories"})
        cats = self._parse_categories(data, self._series_category_names)
        log.info("Fetched %d series categories.", len(cats))
        return cats

    def get_series(self, category_id: str | None = None) -> list[Series]:
        """Series shells, optionally filtered to one category."""
        params: dict[str, Any] = {"action": "get_series"}
        if category_id not in (None, "", "all"):
            params["category_id"] = category_id
        data = self._api(params)
        out: list[Series] = []
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                sid = self._safe_int(item.get("series_id"))
                if sid is None:
                    continue
                raw_cat = str(item.get("category_id") or "")
                out.append(
                    Series(
                        id=sid,
                        name=str(item.get("name") or f"Series {sid}").strip(),
                        category=self._series_category_names.get(raw_cat, raw_cat),
                        icon=(item.get("cover") or None),
                        category_id=raw_cat or None,
                        rating=self._safe_float(item.get("rating")),
                        year=self._year_of(item),
                        plot=(item.get("plot") or None),
                        genre=(item.get("genre") or None),
                    )
                )
        log.info("Fetched %d series.", len(out))
        return out

    def get_series_info(self, series_id: int) -> dict[str, Any]:
        """Full detail for one series (raw ``info`` + ``seasons`` + ``episodes``)."""
        data = self._api({"action": "get_series_info", "series_id": series_id})
        return data if isinstance(data, dict) else {}

    @staticmethod
    def parse_episodes(series_info: dict[str, Any]) -> list[Episode]:
        """Flatten the ``episodes`` map from get_series_info into Episode rows."""
        episodes: list[Episode] = []
        raw = series_info.get("episodes") if isinstance(series_info, dict) else None
        if not isinstance(raw, dict):
            return episodes
        for season_key, items in raw.items():
            if not isinstance(items, list):
                continue
            for ep in items:
                if not isinstance(ep, dict):
                    continue
                eid = XtreamClient._safe_int(ep.get("id"))
                if eid is None:
                    continue
                info = ep.get("info") if isinstance(ep.get("info"), dict) else {}
                episodes.append(
                    Episode(
                        id=eid,
                        title=str(ep.get("title") or f"Episode {ep.get('episode_num')}"),
                        season=XtreamClient._safe_int(ep.get("season"))
                        or XtreamClient._safe_int(season_key)
                        or 1,
                        episode=XtreamClient._safe_int(ep.get("episode_num")) or 0,
                        container=(ep.get("container_extension") or None),
                        duration=(info.get("duration") or None),
                        plot=(info.get("plot") or None),
                        # Panels disagree on the episode-still key.
                        icon=(
                            info.get("movie_image")
                            or info.get("cover_big")
                            or info.get("img")
                            or info.get("cover")
                            or None
                        ),
                    )
                )
        episodes.sort(key=lambda e: (e.season, e.episode))
        return episodes

    def build_vod_url(self, movie: Movie) -> str:
        """Playable URL for a movie."""
        user = quote(self.username, safe="")
        pwd = quote(self.password, safe="")
        ext = (movie.container or "mp4").lstrip(".")
        return f"{self.host}/movie/{user}/{pwd}/{movie.id}.{ext}"

    def build_series_url(self, episode: Episode) -> str:
        """Playable URL for a series episode."""
        user = quote(self.username, safe="")
        pwd = quote(self.password, safe="")
        ext = (episode.container or "mp4").lstrip(".")
        return f"{self.host}/series/{user}/{pwd}/{episode.id}.{ext}"

    def build_url(self, stream: Stream, fmt: str = "ts") -> str:
        """Construct a playable live URL for ``stream`` from its ``stream_id``.

        ``fmt`` is ``"ts"`` (MPEG-TS, default) or ``"m3u8"`` (HLS fallback).
        The URL is always rebuilt from the live id — never cached — because the
        panel re-resolves stream URLs on demand.
        """
        fmt = (fmt or "ts").lstrip(".").lower()
        if fmt not in ("ts", "m3u8"):
            fmt = "ts"
        user = quote(self.username, safe="")
        pwd = quote(self.password, safe="")
        return f"{self.host}/live/{user}/{pwd}/{stream.id}.{fmt}"

    # ------------------------------------------------------------------ #
    def _parse_categories(
        self, data: Any, cache: dict[str, str]
    ) -> list[Category]:
        """Parse a get_*_categories payload and refresh ``cache`` (id->name)."""
        categories: list[Category] = []
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                raw_id = item.get("category_id")
                if raw_id is None:
                    continue
                cid = str(raw_id).strip()
                if not cid:
                    continue
                categories.append(
                    Category(id=cid, name=str(item.get("category_name") or cid))
                )
        cache.clear()
        cache.update({c.id: c.name for c in categories})
        return categories

    @staticmethod
    def _safe_int(value: Any) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _safe_float(value: Any) -> float | None:
        try:
            f = float(value)
        except (TypeError, ValueError):
            return None
        return f if f > 0 else None

    @staticmethod
    def _year_of(item: dict[str, Any]) -> str | None:
        """Best-effort release year from year / releaseDate / release_date."""
        raw = item.get("year") or item.get("releaseDate") or item.get("release_date")
        if not raw:
            return None
        text = str(raw).strip()
        return text[:4] if len(text) >= 4 and text[:4].isdigit() else (text or None)

    @staticmethod
    def _decode_epg(value: Any) -> str:
        """Xtream EPG title/description are base64; decode best-effort."""
        if not value:
            return ""
        try:
            return base64.b64decode(value).decode("utf-8", "replace").strip()
        except (ValueError, TypeError):
            return str(value)
