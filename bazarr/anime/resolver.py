"""Indexed, provider-independent episode placement from a pinned animap v2 snapshot.

Stated regular TVDB -> AniDB placements and catalogue entry parts are resolved here. The result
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
class CatalogueEpisode:
    """AniList entry position and associated MAL IDs, not MAL episode proof."""

    anilist_id: int
    anilist_episode: int
    mal_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class CatalogueResolution:
    status: str
    reason: str
    dataset_sha256: str
    mapping: EpisodeMapping | None = None
    catalogue: CatalogueEpisode | None = None


@dataclass(frozen=True, slots=True)
class _CataloguePart:
    anilist_id: int
    mal_ids: tuple[int, ...]
    kind: str
    start: int
    end: int
    offset: int | None
    combined: bool


def _catalogue_ids(row, key):
    values = tuple(_integer(v) for v in _list(row.get(key, [])))
    if len(set(values)) != len(values):
        raise ValueError("Duplicate catalogue ID")
    return values


def _catalogue_index(entries, anime_last):
    parts = defaultdict(list)
    unknown = set()
    seen = set()
    for entry in entries:
        entry = _dict(entry)
        alid = _integer(entry.get("anilist_id"))
        if alid in seen:
            raise ValueError("Duplicate AniList entry")
        seen.add(alid)
        ids = _dict(entry.get("ids", {}))
        aids = _catalogue_ids(ids, "anidb")
        mal_ids = _catalogue_ids(ids, "mal")
        entry_parts = _list(entry.get("parts", []))
        if not entry_parts:
            unknown.update(aids)
            continue
        part_aids = set()
        offset = 0
        for part in entry_parts:
            part = _dict(part)
            aid = _integer(part.get("anidb_id"))
            part_aids.add(aid)
            if aid not in anime_last:
                raise ValueError("Catalogue part references unknown AniDB row")
            kind = part.get("kind")
            if not isinstance(kind, str) or kind not in KINDS:
                raise ValueError("Unsupported catalogue part kind")
            combined = part.get("combined", False)
            if "combined" in part and combined is not True:
                raise ValueError("Invalid catalogue combined flag")
            if ("start" in part) != ("end" in part):
                raise ValueError("Incomplete catalogue part range")
            highest = anime_last[aid].get(kind)
            if "start" in part:
                if combined or highest is None:
                    raise ValueError("Invalid ranged catalogue part")
                start = _integer(part["start"], high=highest)
                end = _integer(part["end"], low=start, high=highest)
            else:
                start, end = 1, highest
            if combined and kind != "regular":
                raise ValueError("Combined part must be regular")
            if end is None:
                # Unknown length: later offsets cannot be determined either.
                unknown.add(aid)
                offset = None
                continue
            parts[aid].append(_CataloguePart(alid, mal_ids, kind, start, end,
                                             offset, combined))
            if offset is not None:
                offset += 1 if combined else end - start + 1
                if offset > MAX_NUMBER:
                    raise ValueError("Catalogue entry exceeds episode bound")
        if part_aids != set(aids):
            raise ValueError("Catalogue part IDs disagree with entry IDs")
    return (MappingProxyType({key: tuple(value) for key, value in parts.items()}),
            frozenset(unknown))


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
    _default_placements: Mapping[tuple[int, int], tuple[_Placement, ...]]
    _catalogue_parts: Mapping[int, tuple[_CataloguePart, ...]]
    _unknown_catalogue_anime: frozenset[int]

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
        default_placements = defaultdict(list)
        anime_ids = set()
        anime_last = {}
        for anime in _list(data.get("anime")):
            anime = _dict(anime)
            aid = _integer(anime.get("anidb_id"))
            if aid in anime_ids:
                raise ValueError("Duplicate AniDB anime row")
            anime_ids.add(aid)
            anime_last[aid] = {kind: _integer(value, high=MAX_NUMBER)
                               for kind, value in _dict(anime.get("last", {})).items()
                               if kind in KINDS}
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
                        default_placements[key].append(
                            _Placement(aid, kind, start, first, span,
                                       anidb_ids, tvdb_ids, len(targets) != 1))
                        continue
                    placements[key].append(_Placement(aid, kind, start, first, span,
                                                      anidb_ids, tvdb_ids, len(targets) != 1))
        catalogue_parts, unknown_catalogue = _catalogue_index(data["entries"], anime_last)
        return cls(expected_sha256,
                   MappingProxyType({key: tuple(value) for key, value in placements.items()}),
                   frozenset(defaults),
                   MappingProxyType({key: tuple(value) for key, value in default_placements.items()}),
                   catalogue_parts, unknown_catalogue)

    def season_ids(self, series: int, season: int, provider: str) -> tuple[int, ...]:
        """Catalogue identity hints from regular stated or default season placements."""
        _integer(series)
        _integer(season, low=0, high=MAX_NUMBER)
        if provider not in ("mal", "anilist"):
            raise ValueError("Unsupported catalogue")
        if season == 0:
            return ()
        key = (series, season)
        placements = self._placements.get(key, ()) + self._default_placements.get(key, ())
        ids = set()
        for aid in {p.anidb_id for p in placements if p.kind == "regular"}:
            for part in self._catalogue_parts.get(aid, ()):
                if part.kind == "regular":
                    ids.update(part.mal_ids if provider == "mal" else (part.anilist_id,))
        return tuple(sorted(ids))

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

    def resolve_catalogue(self, tvdb_series_id: int, season: int, episode: int, *,
                          tvdb_episode_id: int | None = None) -> CatalogueResolution:
        """Resolve a single AniList entry episode and its associated MAL IDs.

        A MAL ID links an entry, but does not independently establish MAL
        numbering. Default TVDB placement and ambiguous or combined catalogue
        parts never become a single-episode catalogue result.
        """
        base = self.resolve(tvdb_series_id, season, episode,
                            tvdb_episode_id=tvdb_episode_id)
        return self._catalogue_from_mapping(base)

    def _catalogue_from_mapping(self, base):
        def result(status, reason, catalogue=None):
            return CatalogueResolution(status, reason, self.dataset_sha256,
                                       base.mapping, catalogue)

        if base.mapping is None:
            return result(base.status, base.reason)
        m = base.mapping
        if m.anidb_id in self._unknown_catalogue_anime:
            return result("AMBIGUOUS", "unknown_catalogue_part")
        matches = [p for p in self._catalogue_parts.get(m.anidb_id, ())
                   if p.kind == "regular" and p.start <= m.anidb_episode <= p.end]
        if not matches:
            return result("NOT_FOUND", "no_catalogue_part")
        if len(matches) != 1:
            return result("AMBIGUOUS", "multiple_catalogue_parts")
        p = matches[0]
        if p.combined or p.offset is None:
            return result("UNSUPPORTED", "combined_or_unknown_catalogue_position")
        return result("MAPPED", "single_catalogue_part",
                      CatalogueEpisode(p.anilist_id, p.offset + m.anidb_episode - p.start + 1,
                                       p.mal_ids))

    def catalogue_candidate(self, tvdb_series_id: int, season: int, episode: int, *,
                            tvdb_episode_id: int) -> CatalogueResolution:
        """Expose a bounded hypothesis for independent corroboration only.

        Never change resolve()/resolve_catalogue() admission. A default TVDB
        ID may itself be derived from the default offset, so equality is a
        necessary consistency check, not independent episode evidence.
        """
        _integer(tvdb_episode_id)
        base = self.resolve_catalogue(tvdb_series_id, season, episode,
                                      tvdb_episode_id=tvdb_episode_id)
        if base.reason != "default_season_placement":
            return base

        def blocked(status, reason):
            return CatalogueResolution(status, reason, self.dataset_sha256)

        key = (tvdb_series_id, season)
        stated = self._placements.get(key, ())
        defaults = self._default_placements.get(key, ())
        if any(not p.tvdb_ids for p in defaults):
            return blocked("AMBIGUOUS", "default_episode_ids_missing")
        matches = []
        for p in (*stated, *defaults):
            offset = episode - p.tvdb_start
            within = 0 <= offset < p.span
            # A repeated or displaced ID anywhere in this season is a conflict,
            # even if the other run is outside the proposed episode position.
            if p.tvdb_ids.count(tvdb_episode_id) > int(
                    within and bool(p.tvdb_ids) and p.tvdb_ids[offset] == tvdb_episode_id):
                return blocked("CONFLICT", "displaced_or_duplicate_tvdb_episode_id")
            if within:
                matches.append(p)
        if len(matches) != 1 or matches[0].multiple_targets:
            return blocked("AMBIGUOUS" if matches else "NOT_FOUND",
                           "multiple_candidate_placements" if matches else "no_candidate_placement")
        p = matches[0]
        if p.kind != "regular" or not p.tvdb_ids:
            return blocked("UNSUPPORTED", "candidate_not_regular_or_missing_tvdb_id")
        offset = episode - p.tvdb_start
        if p.tvdb_ids[offset] != tvdb_episode_id:
            return blocked("CONFLICT", "candidate_tvdb_episode_id_mismatch")
        mapping = EpisodeMapping(tvdb_series_id, season, episode, tvdb_episode_id,
                                 p.anidb_id, p.anidb_start + offset,
                                 p.anidb_ids[offset] if p.anidb_ids else None)
        proposed = self._catalogue_from_mapping(
            EpisodeResolution("CANDIDATE", "candidate_placement", self.dataset_sha256, mapping))
        if proposed.status != "MAPPED":
            return proposed
        return CatalogueResolution("CANDIDATE", "requires_episode_corroboration",
                                   self.dataset_sha256, mapping, proposed.catalogue)
