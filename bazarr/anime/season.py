"""Lightweight season-first hypotheses. No network or download authorization."""
from dataclasses import dataclass
import unicodedata

from .resolver import MAX_ID, MAX_NUMBER, _integer


@dataclass(frozen=True, slots=True)
class MalSeason:
    mal_id: int
    titles: tuple[str, ...]
    year: int | None
    episodes: int | None
    kind: str
    sequels: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class LocalSeason:
    titles: tuple[str, ...]
    year: int
    episode_count: int
    # True only for regular, contiguous official coordinates starting at 1.
    regular_contiguous: bool


@dataclass(frozen=True, slots=True)
class SeasonPart:
    mal_id: int
    first: int
    last: int
    mal_title: str | None = None


@dataclass(frozen=True, slots=True)
class SeasonMatch:
    status: str
    reason: str
    parts: tuple[SeasonPart, ...] = ()

    def episode(self, number: int) -> tuple[int, int] | None:
        _integer(number, high=MAX_NUMBER)
        if self.status != "CANDIDATE":
            return None
        for part in self.parts:
            if part.first <= number <= part.last:
                return part.mal_id, number - part.first + 1
        return None


def _titles(values):
    return {t for v in values if isinstance(v, str)
            if (t := "".join(c for c in unicodedata.normalize("NFKC", v).casefold()
                             if c.isalnum()))}


def resolve_season(local: LocalSeason, entries: tuple[MalSeason, ...]) -> SeasonMatch:
    """Match exact normalized aliases/year, then count or explicit sequel parts.

    Entries are caller-provided catalogue search results, not proof of exhaustive
    search. No guessing missing counts, release order, specials or branch order.
    Results are search hypotheses only; a missing or ambiguous result escalates.
    """
    _integer(local.year, low=1900, high=2200)
    _integer(local.episode_count, high=MAX_NUMBER)
    if local.regular_contiguous is not True:
        return SeasonMatch("UNSUPPORTED", "non_contiguous_or_special_season")
    aliases = _titles(local.titles)
    if not aliases:
        return SeasonMatch("NOT_FOUND", "no_title")
    by_id = {}
    for entry in entries:
        _integer(entry.mal_id, high=MAX_ID)
        if entry.mal_id in by_id:
            return SeasonMatch("AMBIGUOUS", "duplicate_catalogue_entry")
        by_id[entry.mal_id] = entry
    roots = [e for e in entries if e.kind == "TV" and e.year == local.year
             and _titles(e.titles) & aliases]
    if not roots:
        return SeasonMatch("NOT_FOUND", "no_title_year_match")
    matches = []
    uncertain = False
    for root in roots:
        parts = []
        seen = set()
        current = root
        start = 1
        # A bounded walk over one unambiguous explicit sequel chain.
        for _ in range(8):
            if current.mal_id in seen or current.kind != "TV":
                uncertain = True
                break
            seen.add(current.mal_id)
            if (type(current.episodes) is not int
                    or not 1 <= current.episodes <= MAX_NUMBER
                    or type(current.year) is not int
                    or not local.year <= current.year <= local.year + 2):
                uncertain = True
                break
            end = start + current.episodes - 1
            if end > local.episode_count:
                break
            title = next((t.strip() for t in current.titles if isinstance(t, str)
                          and 0 < len(t.strip()) <= 150 and t.isprintable()), None)
            parts.append(SeasonPart(current.mal_id, start, end, title))
            if end == local.episode_count:
                matches.append(tuple(parts))
                break
            if len(current.sequels) != 1 or current.sequels[0] not in by_id:
                uncertain = True
                break
            following = by_id[current.sequels[0]]
            if type(following.year) is not int or following.year < current.year:
                uncertain = True
                break
            current = following
            start = end + 1
        else:
            uncertain = True
    if len(matches) > 1 or (matches and uncertain):
        return SeasonMatch("AMBIGUOUS", "competing_or_incomplete_season_candidates")
    if len(matches) == 1:
        return SeasonMatch("CANDIDATE", "title_year_count_and_order", matches[0])
    return SeasonMatch("NOT_FOUND", "no_complete_matching_season")



@dataclass(frozen=True, slots=True)
class SeasonIdentityHints:
    mal_ids: tuple[int, ...]
    anilist_ids: tuple[int, ...]
    source: str


def discover_season_ids(series, season, bridge, animap) -> SeasonIdentityHints:
    """TVDB-first discovery; do not resolve any episode or search by title.

    Prefer direct season identity links. Use the existing animap index only
    when the direct source has no identity links. IDs are metadata lookup hints.
    """
    for source, index in (("anibridge", bridge), ("animap", animap)):
        if index is None:
            continue
        mal = index.season_ids(series, season, "mal")
        al = index.season_ids(series, season, "anilist")
        if mal or al:
            return SeasonIdentityHints(mal, al, source)
    return SeasonIdentityHints((), (), "none")
