"""Xtream Codes ``player_api.php`` client.

Exposes a clean provider interface — :meth:`XtreamClient.get_categories`,
:meth:`XtreamClient.get_streams`, :meth:`XtreamClient.build_url` — so a future
VOD/series provider can implement the same shape.

Credentials are never logged. The configured ``host`` must be the panel base
(``http://HOST:PORT``); ``/player_api.php`` is appended by this client.
"""

from __future__ import annotations

import base64
import logging
from typing import Any
from urllib.parse import quote

import requests

from .models import Category, Episode, Movie, Programme, Series, Stream

log = logging.getLogger(__name__)


class XtreamError(Exception):
    """Base error for any Xtream API failure (network, HTTP, bad payload)."""


class AuthError(XtreamError):
    """Authentication failed — wrong credentials or rejected login."""


class AccountInactiveError(AuthError):
    """The account authenticated but is expired / disabled / banned."""


# Account statuses Xtream panels report in user_info["status"].
_OK_STATUSES = {"active", "1", "trial"}


class XtreamClient:
    """Thin, dependency-light wrapper over the Xtream JSON API.

    The instance is cheap to create; all methods do blocking HTTP, so call them
    off the GUI thread (see :mod:`iptv_player.ui.workers`).
    """

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        timeout: float = 15.0,
        session: requests.Session | None = None,
    ) -> None:
        self.host = self._normalize_host(host)
        self.username = username
        self.password = password
        self.timeout = timeout
        self._session = session or requests.Session()
        # A real-ish UA avoids some panels rejecting "python-requests".
        self._session.headers.setdefault(
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) IPTVPlayer/1.0",
        )
        # category_id -> category_name caches, populated by the get_*_categories().
        self._category_names: dict[str, str] = {}
        self._vod_category_names: dict[str, str] = {}
        self._series_category_names: dict[str, str] = {}

    # ------------------------------------------------------------------ #
    # URL helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _normalize_host(host: str) -> str:
        """Strip whitespace, trailing slash, and an accidental player_api.php."""
        h = (host or "").strip()
        # Drop a trailing path the user may have pasted in.
        for suffix in ("/player_api.php", "/panel_api.php", "/"):
            if h.lower().endswith(suffix):
                h = h[: -len(suffix)]
        return h.rstrip("/")

    def _api(self, params: dict[str, Any] | None = None) -> Any:
        """GET player_api.php with auth params merged in; return parsed JSON."""
        url = f"{self.host}/player_api.php"
        query: dict[str, Any] = {
            "username": self.username,
            "password": self.password,
        }
        if params:
            query.update(params)
        try:
            resp = self._session.get(url, params=query, timeout=self.timeout)
            resp.raise_for_status()
        except requests.RequestException as exc:
            # Never include the query (credentials) in the message.
            raise XtreamError(f"Network error contacting {self.host}: {exc}") from exc
        try:
            return resp.json()
        except ValueError as exc:
            raise XtreamError(
                f"Server returned non-JSON response (HTTP {resp.status_code})."
            ) from exc

    # ------------------------------------------------------------------ #
    # Public provider interface
    # ------------------------------------------------------------------ #
    def authenticate(self) -> dict[str, Any]:
        """Validate the login. Returns ``user_info`` on success.

        Raises :class:`AuthError` if ``auth != 1``, or
        :class:`AccountInactiveError` if the account is expired/disabled.
        """
        data = self._api()
        if not isinstance(data, dict):
            raise AuthError("Unexpected authentication response from server.")

        info = data.get("user_info") or {}
        if str(info.get("auth")) != "1":
            msg = info.get("message") or "Authentication failed — check your credentials."
            raise AuthError(str(msg))

        status = str(info.get("status") or "").strip().lower()
        if status and status not in _OK_STATUSES:
            raise AccountInactiveError(f"Account status is '{info.get('status')}'.")

        log.info(
            "Auth OK (status=%s, max_connections=%s, exp_date=%s).",
            info.get("status"),
            info.get("max_connections"),
            info.get("exp_date"),
        )
        return info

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
