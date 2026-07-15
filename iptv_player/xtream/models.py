"""Generic, VOD-extensible content model.

Every browsable item is a :class:`Stream`. Only ``kind="live"`` is produced in
this version, but the shape reserves ``"vod"`` / ``"series"`` so a future VOD
provider can implement the same interface without a rewrite.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Category:
    """A content category (e.g. a live-TV group)."""

    id: str
    name: str


@dataclass(frozen=True, slots=True)
class Stream:
    """A single playable item.

    Attributes mirror the suggested data model in the build spec. ``id`` is the
    Xtream ``stream_id``; the playable URL is built on demand from it (never
    cached) because the panel re-resolves stream URLs per request.
    """

    id: int  # stream_id
    name: str
    category: str  # category_name (resolved) or raw category_id
    icon: str | None = None  # stream_icon URL
    epg_id: str | None = None  # epg_channel_id
    kind: str = "live"  # "live" now; "vod" / "series" reserved
    num: int | None = None  # provider-supplied channel number, for sorting
    category_id: str | None = None  # raw category id this stream belongs to


@dataclass(frozen=True, slots=True)
class Movie:
    """A VOD movie (Xtream ``get_vod_streams`` item)."""

    id: int  # vod stream_id
    name: str
    category: str
    icon: str | None = None  # poster / stream_icon
    category_id: str | None = None
    rating: float | None = None  # 0–10
    year: str | None = None
    added: int | None = None  # unix ts
    container: str | None = None  # container_extension, for the playable URL
    kind: str = "vod"


@dataclass(frozen=True, slots=True)
class Series:
    """A series shell (Xtream ``get_series`` item); episodes load on demand."""

    id: int  # series_id
    name: str
    category: str
    icon: str | None = None  # cover
    category_id: str | None = None
    rating: float | None = None  # 0–10
    year: str | None = None
    plot: str | None = None
    genre: str | None = None
    kind: str = "series"


@dataclass(frozen=True, slots=True)
class Episode:
    """One episode within a series (from ``get_series_info``)."""

    id: int  # episode id, used to build the playable URL
    title: str
    season: int
    episode: int
    container: str | None = None
    duration: str | None = None
    plot: str | None = None
    icon: str | None = None  # thumbnail / movie_image
    kind: str = "episode"
    # Denormalized parent-series display name (the payload itself doesn't
    # carry it) — stamped by SeriesDetail via dataclasses.replace() so the
    # player overlay / download filename can say "Series — S01E03".
    series_name: str | None = None

    @property
    def name(self) -> str:
        """Playable items are handled generically via ``.name`` (player
        controller, OSD, home page) — alias the episode title so an Episode
        can flow through the same code paths as Stream/Movie."""
        return self.title


@dataclass(frozen=True, slots=True)
class Programme:
    """One EPG programme on a channel timeline."""

    title: str
    start: int  # unix ts
    end: int  # unix ts
    description: str = ""
