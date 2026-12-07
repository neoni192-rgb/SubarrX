"""Opt-in owner-scoped anime resolution shared by Provider Hub.

No automatic metadata download or global network activity at startup.
Operator supplies pinned local crosswalks. MAL metadata is optional.
"""
from functools import lru_cache
import logging
import json
import os
from pathlib import Path
from types import SimpleNamespace

from .anibridge import AniBridgeEpisodeIndex
from .corroboration import compare_mal_episode
from .jikan import configured_mal_client, JikanError
from .resolver import AnimeEpisodeIndex, MAX_DATASET_BYTES
from .sonarr import resolve_owned_sonarr_context, strict_crosswalk_agrees, bridge_pair_absent
from .anilist import AniListScheduleClient

logger = logging.getLogger(__name__)

_OWNER_KEYS = ("arr_instance_id", "sonarrSeriesId", "sonarrEpisodeId",
               "series_tvdb_id", "season", "episode")


def owner_key(video):
    values = tuple(getattr(video, k, None) for k in _OWNER_KEYS)
    return values if all(type(v) is int and v > 0 for v in values) else None


def manual_map_blocks_hint(config, video):
    """Do not resolve an already mapped season or bypass malformed configuration."""
    try:
        entries = json.loads(config.get("maps_json") or "[]")
        if not isinstance(entries, list) or len(entries) > 1000:
            return True
        for row in entries:
            if not isinstance(row, dict):
                continue
            raw = row.get("tvdb_series_id")
            if isinstance(raw, bool) or not str(raw or "").strip().isdecimal():
                continue
            if int(raw) == getattr(video, "series_tvdb_id", None):
                if int(row.get("season", -1)) == getattr(video, "season", None):
                    return True
        return False
    except (ValueError, TypeError):
        return True


class AnimeRuntime:
    def __init__(self, bridge, animap, metadata, database, *, client_factory=None, anilist=None):
        self.bridge = bridge
        self.animap = animap
        self.metadata = metadata
        self.database = database
        self.client_factory = client_factory
        self.anilist = anilist

    def resolve(self, video):
        if owner_key(video) is None:
            return None
        try:
            return resolve_owned_sonarr_context(
                video, self.database, self.bridge, self.animap, self.metadata,
                client_factory=self.client_factory, allow_fallback=True, prefer_crosswalk=True,
                anilist=self.anilist)
        except Exception as exc:
            logger.warning("Anime owner metadata unavailable (%s)", type(exc).__name__)
            return None

    def verify(self, context):
        if context is None or context.official is None:
            return False
        h = context.hint
        official = context.official
        if (official.series_id, official.season, official.episode) != (
                h.tvdb_series_id, h.season, h.episode):
            return False
        try:
            if strict_crosswalk_agrees(official, h, self.bridge, self.animap):
                return True
            other = self.bridge.resolve(h.tvdb_series_id, h.season, h.episode)
            if context.anilist_dates:
                if (self.anilist is None or not bridge_pair_absent(other)
                        or h.mal_episode != h.episode or len(context.anilist_dates) != h.episode
                        or context.anilist_dates[-1] != official.air_date):
                    return False
                base = self.animap.catalogue_candidate(h.tvdb_series_id, h.season, h.episode,
                                                       tvdb_episode_id=official.episode_id)
                cat = base.catalogue
                if (base.status not in ("MAPPED", "CANDIDATE") or cat is None
                        or cat.mal_ids != (h.mal_id,) or cat.anilist_episode != h.episode
                        or self.bridge.season_ids(h.tvdb_series_id, h.season, "anilist") != (cat.anilist_id,)
                        or self.bridge.season_ids(h.tvdb_series_id, h.season, "mal") != (h.mal_id,)):
                    return False
                return self.anilist.matches(cat.anilist_id, h.mal_id, context.anilist_dates)
            target = other.mal
            if (target.status != "CANDIDATE" or target.episode is None
                    or (target.episode.catalogue_id, target.episode.episode)
                    != (h.mal_id, h.mal_episode)):
                return False
            if context.season_agreement is True:
                return True
            if self.metadata is None:
                return False
            evidence = self.metadata.get(h.mal_id).evidence
            return compare_mal_episode(context.official, evidence, h.mal_id,
                                       h.mal_episode)[0] == "CORROBORATED"
        except (ValueError, TypeError, OSError, JikanError):
            return False

    def revalidate(self, key, expected_hint, expected_official):
        if not isinstance(key, tuple) or len(key) != len(_OWNER_KEYS):
            return None
        if not all(type(v) is int and v > 0 for v in key):
            return None
        video = SimpleNamespace(**dict(zip(_OWNER_KEYS, key)))
        context = self.resolve(video)
        if (context is None or context.hint != expected_hint
                or context.official != expected_official or not self.verify(context)):
            return None
        return context


def _read_dataset(path):
    with path.open("rb") as stream:
        return stream.read(MAX_DATASET_BYTES + 1)


@lru_cache(maxsize=1)
def _load_runtime(directory, bridge_sha, animap_sha, endpoint, anilist_enabled=False, mal_mode=None):
    root = Path(directory)
    bridge = AniBridgeEpisodeIndex.from_bytes(_read_dataset(root / "anibridge.json"), bridge_sha)
    animap = AnimeEpisodeIndex.from_bytes(_read_dataset(root / "animap.json"), animap_sha)
    from app.database import database
    metadata = configured_mal_client(endpoint, root / "cache", mal_mode)
    anilist = AniListScheduleClient() if anilist_enabled else None
    return AnimeRuntime(bridge, animap, metadata, database, anilist=anilist)


def configured_runtime():
    """Only explicit host-side configuration enables the resolver."""
    if os.environ.get("SUBARRX_ANIME_RESOLVER_ENABLED") != "1":
        return None
    values = tuple(os.environ.get(k) for k in (
        "SUBARRX_ANIME_RESOLVER_DIR", "SUBARRX_ANIBRIDGE_SHA256",
        "SUBARRX_ANIMAP_SHA256"))
    if not all(values):
        return None
    try:
        args = (*values, os.environ.get("SUBARRX_ANIME_JIKAN_URL"))
        mode = os.environ.get("SUBARRX_ANIME_MAL_MODE")
        if mode is not None:
            return _load_runtime(*args, os.environ.get("SUBARRX_ANIME_ANILIST_ENABLED") == "1", mode)
        if os.environ.get("SUBARRX_ANIME_ANILIST_ENABLED") == "1":
            return _load_runtime(*args, True)
        return _load_runtime(*args)
    except (OSError, ValueError, TypeError, JikanError):
        logger.warning("Anime resolver unavailable: local snapshot or endpoint configuration invalid")
        return None
