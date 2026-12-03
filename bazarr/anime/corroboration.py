"""Independent episode metadata comparison for default-placement candidates.

The caller supplies owner-verified Sonarr metadata and a complete response
from the chosen MAL episode list (e.g. Jikan). This module performs no I/O
and never authorizes a provider download.
"""
from dataclasses import dataclass
from datetime import date
import re
import unicodedata

from .resolver import AnimeEpisodeIndex, CatalogueResolution


@dataclass(frozen=True, slots=True)
class OfficialEpisode:
    series_id: int
    season: int
    episode: int
    episode_id: int
    title: str
    air_date: date


@dataclass(frozen=True, slots=True)
class MalEpisode:
    number: int
    titles: tuple[str, ...]
    air_date: date | None


@dataclass(frozen=True, slots=True)
class MalEpisodeList:
    mal_id: int
    episodes: tuple[MalEpisode, ...]
    complete: bool


def _title(value):
    if not isinstance(value, str):
        return ""
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold()
                   if c.isalnum())


def _specific_title(value):
    if not value or value.isdecimal():
        return False
    return not re.fullmatch(r"(?:episode|ep|odcinek|\u7b2c|\u8a71)\d+(?:\u8a71)?", value)


def corroborate(index: AnimeEpisodeIndex, official: OfficialEpisode,
                evidence: MalEpisodeList) -> CatalogueResolution:
    """Return CORROBORATED only for exact, unique episode title/date evidence.

    Not a replacement for the strict lookup, not a proof of MAL/ANSI numbering
    equivalence across a whole season. Source provenance/freshness and ownership
    must be checked by the caller before invoking this offline comparator.
    """
    base = index.catalogue_candidate(official.series_id, official.season,
                                     official.episode, tvdb_episode_id=official.episode_id)
    if base.status != "CANDIDATE":
        return base

    def result(status, reason):
        return CatalogueResolution(status, reason, base.dataset_sha256,
                                   base.mapping, base.catalogue if status == "CORROBORATED" else None)

    if base.catalogue.mal_ids != (evidence.mal_id,) or type(evidence.mal_id) is not int:
        return result("CONFLICT", "mal_identity_mismatch_or_ambiguous")
    status, reason = compare_mal_episode(official, evidence, evidence.mal_id,
                                         base.catalogue.anilist_episode)
    return result(status, reason)


def compare_mal_episode(official: OfficialEpisode, evidence: MalEpisodeList,
                        expected_mal_id: int, expected_number: int) -> tuple[str, str]:
    """Compare explicit MAL coordinates; never infer them from AniList."""
    if (type(expected_mal_id) is not int or expected_mal_id < 1
            or type(expected_number) is not int or expected_number < 1
            or type(evidence.mal_id) is not int or evidence.mal_id != expected_mal_id):
        return "CONFLICT", "mal_identity_or_coordinate_mismatch"
    if evidence.complete is not True:
        return ("UNSUPPORTED", "incomplete_mal_episode_list")
    if type(official.air_date) is not date or not _specific_title(_title(official.title)):
        return ("UNSUPPORTED", "missing_or_generic_official_metadata")
    numbers = set()
    matches = []
    proposed = None
    target_title = _title(official.title)
    for row in evidence.episodes:
        if type(row.number) is not int or row.number < 1 or row.number in numbers:
            return ("CONFLICT", "invalid_or_duplicate_mal_episode_number")
        numbers.add(row.number)
        titles = {_title(t) for t in row.titles} - {""}
        if row.number == expected_number:
            proposed = row
        # A missing date for the same title, or a missing title for the same
        # date, cannot prove uniqueness in the fetched list.
        if (target_title in titles and type(row.air_date) is not date
                or row.air_date == official.air_date and not titles):
            return ("UNSUPPORTED", "incomplete_competing_episode_metadata")
        if row.air_date == official.air_date and target_title in titles:
            matches.append(row.number)
    if proposed is None:
        return ("NOT_FOUND", "mal_episode_not_listed")
    if matches != [expected_number]:
        return ("AMBIGUOUS" if len(matches) > 1 else "CONFLICT",
                      "title_date_not_unique_at_proposed_episode")
    return ("CORROBORATED", "unique_exact_mal_title_and_air_date")
