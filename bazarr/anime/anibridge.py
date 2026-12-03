"""Read-only, SHA256-pinned AniBridge v3 TVDB catalogue crosswalk.

Only direct, finite, one-to-one ranges are proposed. A candidate is not
independent corroboration of animap and never authorizes subtitle downloads.
AniList and MAL episode coordinates are deliberately separate.
"""
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
import re
from types import MappingProxyType
from typing import Mapping

from .resolver import MAX_DATASET_BYTES, MAX_ID, MAX_NUMBER, _integer, _object, _reject_constant


_SOURCE = re.compile(r"tvdb_show:([1-9][0-9]{0,18}):s(0|[1-9][0-9]{0,6})")
_TARGET = re.compile(r"(anilist|mal):([1-9][0-9]{0,18})")
_RANGE = re.compile(r"([1-9][0-9]{0,6})(?:-([1-9][0-9]{0,6})?)?")
_SEGMENTS = re.compile(r"[1-9][0-9]{0,6}(?:-[1-9][0-9]{0,6})?(?:,[1-9][0-9]{0,6}(?:-[1-9][0-9]{0,6})?)*(?:\|-?(?:0|[1-9][0-9]{0,6}))?")


@dataclass(frozen=True, slots=True)
class BridgeEpisode:
    catalogue_id: int
    episode: int


@dataclass(frozen=True, slots=True)
class BridgeTarget:
    status: str
    episode: BridgeEpisode | None = None


@dataclass(frozen=True, slots=True)
class BridgeResolution:
    status: str
    reason: str
    dataset_sha256: str
    anilist: BridgeTarget
    mal: BridgeTarget


@dataclass(frozen=True, slots=True)
class _Rule:
    catalogue_id: int
    start: int
    end: int | None
    target_start: int | None


def _range(value):
    if not isinstance(value, str):
        raise ValueError("Invalid AniBridge range")
    m = _RANGE.fullmatch(value)
    if m is None:
        raise ValueError("Invalid AniBridge range")
    start = _integer(int(m[1]), high=MAX_NUMBER)
    end = None if value.endswith("-") else _integer(
        int(m[2]) if m[2] else start, low=start, high=MAX_NUMBER)
    return start, end


def _target_start(value, start, end):
    # Explicit unmapping, open, segmented and ratio ranges are not silently
    # reduced to a one-to-one mapping. Preserve the affected source interval.
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid AniBridge target range")
    if _RANGE.fullmatch(value):
        first, last = _range(value)
        if end is None or last is None or end - start != last - first:
            return None
        return first
    if not _SEGMENTS.fullmatch(value):
        raise ValueError("Invalid AniBridge target range")
    return None


@dataclass(frozen=True, slots=True)
class AniBridgeEpisodeIndex:
    dataset_sha256: str
    _rules: Mapping[tuple[int, int, str], tuple[_Rule, ...]]
    _identities: Mapping[tuple[int, int, str], tuple[int, ...]]

    @classmethod
    def from_bytes(cls, raw: bytes, expected_sha256: str):
        """Load the v3 release asset using an externally supplied digest.

        The release may omit schema metadata; pin and select the v3 asset
        outside this parser. No includes, networking or inferred reverse edges.
        """
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_DATASET_BYTES:
            raise ValueError("Invalid AniBridge dataset size")
        if not isinstance(expected_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_sha256):
            raise ValueError("Expected lowercase SHA256 required")
        if hashlib.sha256(raw).hexdigest() != expected_sha256:
            raise ValueError("AniBridge SHA256 mismatch")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                          parse_constant=_reject_constant)
        if not isinstance(data, dict):
            raise ValueError("Invalid AniBridge dataset")
        if data.get("$includes"):
            raise ValueError("AniBridge includes are unsupported")
        meta = data.get("$meta", {})
        if not isinstance(meta, dict):
            raise ValueError("Invalid AniBridge metadata")
        version = meta.get("schema_version")
        if version is not None and (not isinstance(version, str)
                                    or not re.fullmatch(r"3(?:\.[0-9]+){0,2}", version)):
            raise ValueError("Unsupported AniBridge schema version")
        rules = defaultdict(list)
        identities = defaultdict(set)
        for source, targets in data.items():
            if not source.startswith("tvdb_show:"):
                continue
            sm = _SOURCE.fullmatch(source)
            if sm is None or not isinstance(targets, dict):
                raise ValueError("Invalid AniBridge TVDB source")
            series = _integer(int(sm[1]), high=MAX_ID)
            season = _integer(int(sm[2]), low=0, high=MAX_NUMBER)
            for target, ranges in targets.items():
                if not target.startswith(("anilist:", "mal:")):
                    continue
                tm = _TARGET.fullmatch(target)
                if tm is None or not isinstance(ranges, dict):
                    raise ValueError("Invalid AniBridge catalogue target")
                catalogue_id = _integer(int(tm[2]), high=MAX_ID)
                identities[(series, season, tm[1])].add(catalogue_id)
                for source_range, target_range in ranges.items():
                    start, end = _range(source_range)
                    mapped = _target_start(target_range, start, end)
                    rules[(series, season, tm[1])].append(
                        _Rule(catalogue_id, start, end, mapped))
        return cls(expected_sha256, MappingProxyType(
            {key: tuple(value) for key, value in rules.items()}),
            MappingProxyType({key: tuple(sorted(value)) for key, value in identities.items()}))

    def season_ids(self, series: int, season: int, provider: str) -> tuple[int, ...]:
        """Direct catalogue identity hints, including links without episode ranges."""
        _integer(series)
        _integer(season, low=0, high=MAX_NUMBER)
        if provider not in ("mal", "anilist"):
            raise ValueError("Unsupported catalogue")
        if season == 0:
            return ()
        return self._identities.get((series, season, provider), ())

    def _lookup(self, series, season, episode, provider):
        hits = []
        for rule in self._rules.get((series, season, provider), ()):
            if episode < rule.start or (rule.end is not None and episode > rule.end):
                continue
            if rule.target_start is None:
                return BridgeTarget("UNSUPPORTED")
            hits.append(BridgeEpisode(rule.catalogue_id,
                                      rule.target_start + episode - rule.start))
        if len(hits) > 1:
            return BridgeTarget("AMBIGUOUS")
        if not hits:
            return BridgeTarget("NOT_FOUND")
        return BridgeTarget("CANDIDATE", hits[0])

    def resolve(self, series: int, season: int, episode: int) -> BridgeResolution:
        """Resolve TVDB official season/episode, not an absolute episode.

        This dataset does not supply official TVDB episode IDs. The caller
        must verify owner and episode identity using Sonarr before combining
        evidence. Matching another crosswalk is not proof of independence.
        """
        _integer(series)
        _integer(season, low=0, high=MAX_NUMBER)
        _integer(episode, high=MAX_NUMBER)
        if season == 0:
            unsupported = BridgeTarget("UNSUPPORTED")
            return BridgeResolution("UNSUPPORTED", "special_season",
                                    self.dataset_sha256, unsupported, unsupported)
        al = self._lookup(series, season, episode, "anilist")
        mal = self._lookup(series, season, episode, "mal")
        states = {al.status, mal.status}
        if states == {"CANDIDATE"}:
            status, reason = "CANDIDATE", "direct_finite_catalogue_ranges"
        elif "UNSUPPORTED" in states:
            status, reason = "UNSUPPORTED", "complex_or_unmapped_range"
        elif "AMBIGUOUS" in states:
            status, reason = "AMBIGUOUS", "competing_catalogue_ranges"
        else:
            status, reason = "NOT_FOUND", "incomplete_catalogue_pair"
        return BridgeResolution(status, reason, self.dataset_sha256, al, mal)
