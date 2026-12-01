"""Indexed, provider-independent episode placement from a pinned animap v2 snapshot.

Only stated regular TVDB -> AniDB placements are resolved here. The result
does not identify a subtitle catalogue entry or authorize a download.
"""
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
import re
from types import MappingProxyType
from typing import Mapping


MAX_DATASET_BYTES = 32 * 1024 * 1024
MAX_NUMBER = 1048576
MAX_ID = (1 << 63) - 1
KINDS = frozenset(("regular", "special", "credit", "promotion", "parody", "other"))


def _integer(value, low=1, high=MAX_ID):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid animap integer")
    return value


def _object(pairs):
    result = {}
    seen = set()
    for key, value in pairs:
        folded = key.casefold()
        if folded in seen:
            raise ValueError("Duplicate animap key")
        seen.add(folded)
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("Invalid animap JSON constant")


def _list(value):
    if not isinstance(value, list):
        raise ValueError("Invalid animap list")
    return value


def _dict(value):
    if not isinstance(value, dict):
        raise ValueError("Invalid animap object")
    return value


def _ids(row, key, span):
    if key not in row:
        return ()
    values = _list(row[key])
    if len(values) != span:
        raise ValueError("Animap episode ID count does not match run")
    return tuple(_integer(value) for value in values)


@dataclass(frozen=True, slots=True)
class EpisodeMapping:
    tvdb_series_id: int
    tvdb_season: int
    tvdb_episode: int
    tvdb_episode_id: int | None
    anidb_id: int
    anidb_episode: int
    anidb_episode_id: int | None


@dataclass(frozen=True, slots=True)
class EpisodeResolution:
    status: str
    reason: str
    dataset_sha256: str
    mapping: EpisodeMapping | None = None


@dataclass(frozen=True, slots=True)
class _Placement:
    anidb_id: int
    kind: str
    anidb_start: int
    tvdb_start: int
    span: int
    anidb_ids: tuple[int, ...]
    tvdb_ids: tuple[int, ...]
    multiple_targets: bool


@dataclass(frozen=True, slots=True)
class AnimeEpisodeIndex:
    """One immutable snapshot, with compact runs grouped by TVDB series/season.

    No network I/O, automatic refresh, title guessing or shared mutable
    configuration. Load a new snapshot explicitly; reuse this index for queries.
    The supplied digest must come from a separately trusted release reference.
    """

    dataset_sha256: str
    _placements: Mapping[tuple[int, int], tuple[_Placement, ...]]
    _default_seasons: frozenset[tuple[int, int]]

    @classmethod
    def from_bytes(cls, raw: bytes, expected_sha256: str):
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_DATASET_BYTES:
            raise ValueError("Invalid animap dataset size")
        if not isinstance(expected_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_sha256):
            raise ValueError("Expected lowercase SHA256 required")
        if hashlib.sha256(raw).hexdigest() != expected_sha256:
            raise ValueError("Animap SHA256 mismatch")
        data = _dict(json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                                parse_constant=_reject_constant))
        if (type(data.get("version")) is not int or data["version"] != 2
                or not isinstance(data.get("generated_at"), str)
                or not isinstance(data.get("attribution"), dict)
                or not isinstance(data.get("entries"), list)
                or not isinstance(data.get("sources"), dict)
                or set(data["sources"]) != {"mapping", "anidb"}):
            raise ValueError("Unsupported animap v2 dataset")
        placements = defaultdict(list)
        defaults = set()
        anime_ids = set()
        for anime in _list(data.get("anime")):
            anime = _dict(anime)
            aid = _integer(anime.get("anidb_id"))
            if aid in anime_ids:
                raise ValueError("Duplicate AniDB anime row")
            anime_ids.add(aid)
            parent = _integer(anime["tvdb_id"]) if "tvdb_id" in anime else None
            previous_end = {}
            for run in _list(anime.get("episodes", [])):
                run = _dict(run)
                kind = run.get("kind")
                if not isinstance(kind, str) or kind not in KINDS:
                    raise ValueError("Unsupported animap episode kind")
                start = _integer(run.get("start"), high=MAX_NUMBER)
                end = _integer(run.get("end"), low=start, high=MAX_NUMBER)
                if start <= previous_end.get(kind, 0):
                    raise ValueError("Overlapping or unordered AniDB runs")
                previous_end[kind] = end
                span = end - start + 1
                anidb_ids = _ids(run, "anidb_episode_ids", span)
                targets = _list(run.get("tvdb", []))
                for target in targets:
                    target = _dict(target)
                    series = _integer(target.get("series", parent))
                    season = _integer(target.get("season"), low=0, high=MAX_NUMBER)
                    first = _integer(target.get("episode"), high=MAX_NUMBER)
                    if first + span - 1 > MAX_NUMBER:
                        raise ValueError("Animap TVDB run exceeds episode bound")
                    tvdb_ids = _ids(target, "episode_ids", span)
                    key = (series, season)
                    if "default" in target:
                        if target["default"] is not True:
                            raise ValueError("Invalid animap default flag")
                        # A default states a season but not an explicit episode.
                        # It may compete with a stated placement in that season.
                        defaults.add(key)
                        continue
                    placements[key].append(_Placement(aid, kind, start, first, span,
                                                      anidb_ids, tvdb_ids, len(targets) != 1))
        return cls(expected_sha256,
                   MappingProxyType({key: tuple(value) for key, value in placements.items()}),
                   frozenset(defaults))

    def resolve(self, tvdb_series_id: int, season: int, episode: int, *,
                tvdb_episode_id: int | None = None) -> EpisodeResolution:
        """Resolve only an official TVDB episode, never absolute numbering."""
        _integer(tvdb_series_id)
        _integer(season, low=0, high=MAX_NUMBER)
        _integer(episode, high=MAX_NUMBER)
        if tvdb_episode_id is not None:
            _integer(tvdb_episode_id)

        def result(status, reason, mapping=None):
            return EpisodeResolution(status, reason, self.dataset_sha256, mapping)

        if season == 0:
            return result("UNSUPPORTED", "special_season")
        key = (tvdb_series_id, season)
        if key in self._default_seasons:
            return result("AMBIGUOUS", "default_season_placement")
        matches = [p for p in self._placements.get(key, ())
                   if p.tvdb_start <= episode < p.tvdb_start + p.span]
        if not matches:
            return result("NOT_FOUND", "no_stated_placement")
        if len(matches) != 1 or matches[0].multiple_targets:
            return result("AMBIGUOUS", "multiple_placements")
        p = matches[0]
        if p.kind != "regular":
            return result("UNSUPPORTED", "nonregular_anidb_episode")
        offset = episode - p.tvdb_start
        mapped_tvdb_id = p.tvdb_ids[offset] if p.tvdb_ids else None
        if tvdb_episode_id is not None:
            if mapped_tvdb_id is None:
                return result("UNSUPPORTED", "tvdb_episode_id_unavailable")
            if tvdb_episode_id != mapped_tvdb_id:
                return result("CONFLICT", "tvdb_episode_id_mismatch")
        mapping = EpisodeMapping(tvdb_series_id, season, episode, mapped_tvdb_id,
                                 p.anidb_id, p.anidb_start + offset,
                                 p.anidb_ids[offset] if p.anidb_ids else None)
        return result("MAPPED", "single_stated_regular_placement", mapping)
