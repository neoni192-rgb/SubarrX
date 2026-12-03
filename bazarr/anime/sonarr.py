"""Owner-scoped Sonarr metadata adapter for the cheap search path."""
from dataclasses import dataclass
from datetime import date

from requests import RequestException

from .resolver import MAX_NUMBER, MAX_ID
from .search_hint import AnimeSearchHint, resolve_search_hint
from .corroboration import OfficialEpisode, compare_mal_episode
from .jikan import JikanError
from .season import LocalSeason


def _positive(value, maximum=MAX_ID):
    return type(value) is int and 0 < value <= maximum


def _same_id(value, expected):
    return _positive(value) and value == expected


def _season_context(show, rows, series, tvdb, season, episode, episode_id, *, allow_standard=False):
    if (not isinstance(show, dict) or show.get("seriesType") not in (("anime", "standard") if allow_standard else ("anime",))
            or not _same_id(show.get("id"), series) or not _same_id(show.get("tvdbId"), tvdb)
            or not isinstance(rows, list) or not 0 < len(rows) <= 20000):
        return None
    selected = []
    for row in rows:
        if not isinstance(row, dict) or not _same_id(row.get("seriesId"), series):
            return None
        number = row.get("seasonNumber")
        if type(number) is not int or number < 0:
            return None
        if number == season:
            if (not _positive(row.get("episodeNumber"), MAX_NUMBER)
                    or not _positive(row.get("id"))):
                return None
            selected.append(row)
    selected.sort(key=lambda row: row["episodeNumber"])
    if ([row["episodeNumber"] for row in selected] != list(range(1, len(selected) + 1))
            or len({row["id"] for row in selected}) != len(selected)
            or not 1 <= episode <= len(selected)
            or selected[episode - 1]["id"] != episode_id):
        return None
    try:
        premiere = date.fromisoformat(selected[0]["airDate"]).year
    except (KeyError, ValueError, TypeError):
        return None
    title = show.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    aliases = [title]
    alternate = show.get("alternateTitles", [])
    if isinstance(alternate, list):
        aliases.extend(
            row["title"] for row in alternate
            if (isinstance(row, dict) and row.get("seasonNumber") in (None, -1, season)
                and isinstance(row.get("title"), str) and row["title"].strip())
        )
    return LocalSeason(tuple(dict.fromkeys(aliases)), premiere, len(selected), True)


@dataclass(frozen=True, slots=True)
class OwnedAnimeResolution:
    hint: AnimeSearchHint
    official: OfficialEpisode | None
    season_agreement: bool = False
    anilist_dates: tuple[date, ...] = ()


def strict_crosswalk_agrees(official, hint, bridge, animap):
    """Conservative local mapping policy, not independent episode metadata.

    Require the official TVDB episode ID in a stated animap placement,
    agreeing AniList coordinates and a single MAL identity, and a direct
    finite MAL range. Divergent catalogue numbering needs more evidence.
    """
    if official is None or bridge is None or animap is None:
        return False
    if (official.series_id, official.season, official.episode) != (
            hint.tvdb_series_id, hint.season, hint.episode):
        return False
    base = animap.resolve_catalogue(official.series_id, official.season, official.episode,
                                    tvdb_episode_id=official.episode_id)
    other = bridge.resolve(official.series_id, official.season, official.episode)
    if base.status != "MAPPED" or base.catalogue is None or other.status != "CANDIDATE":
        return False
    al, mal = other.anilist.episode, other.mal.episode
    return (al is not None and mal is not None
            and base.catalogue.mal_ids == (hint.mal_id,)
            and (base.catalogue.anilist_id, base.catalogue.anilist_episode)
            == (al.catalogue_id, al.episode)
            and (mal.catalogue_id, mal.episode) == (hint.mal_id, hint.mal_episode)
            and al.episode == mal.episode)


@dataclass(frozen=True, slots=True)
class SeasonCoverage:
    agreed: int
    animap_covered: int
    identity: tuple[int, int] | None


def bridge_pair_absent(result):
    return (result.status == "NOT_FOUND"
            and result.reason == "incomplete_catalogue_pair"
            and result.anilist.status == result.mal.status == "NOT_FOUND"
            and result.anilist.episode is None and result.mal.episode is None)


def season_coverage(tvdb, season, rows, local, bridge, animap):
    """Allow missing suffixes on either side, never holes or contradictions.

    Full exact agreement can include split seasons/offsets. Once either
    source runs out, all remaining available coordinates must be the same
    single catalogue pair with one-to-one numbering. A missing source may
    not reappear. Only the jointly covered prefix is locally verified.
    """
    if bridge is None or animap is None or not 1 <= local.episode_count <= 1000:
        return None
    selected = sorted((r for r in rows if r["seasonNumber"] == season),
                      key=lambda row: row["episodeNumber"])
    if [r["episodeNumber"] for r in selected] != list(range(1, local.episode_count + 1)):
        return None
    ids, targets = set(), set()
    identity = None
    simple = True
    animap_missing = bridge_missing = False
    agreed = animap_covered = 0
    for row in selected:
        eid, ep = row.get("tvdbId"), row["episodeNumber"]
        if not _positive(eid) or eid in ids:
            return None
        ids.add(eid)
        base = animap.catalogue_candidate(tvdb, season, ep, tvdb_episode_id=eid)
        other = bridge.resolve(tvdb, season, ep)
        al, mal = other.anilist.episode, other.mal.episode
        base_absent = base.status == "NOT_FOUND" and base.reason == "no_candidate_placement"
        other_absent = bridge_pair_absent(other)
        if not base_absent and (animap_missing or base.status not in ("MAPPED", "CANDIDATE")
                                or base.catalogue is None or len(base.catalogue.mal_ids) != 1):
            return None
        if not other_absent and (bridge_missing or other.status != "CANDIDATE"
                                or other.anilist.status != "CANDIDATE"
                                or other.mal.status != "CANDIDATE" or al is None or mal is None
                                or al.episode != mal.episode):
            return None
        if not base_absent:
            cat = base.catalogue
            base_pair = (cat.anilist_id, cat.mal_ids[0])
            animap_covered = ep
        if not other_absent:
            bridge_pair = (al.catalogue_id, mal.catalogue_id)
        if base_absent or other_absent:
            if not simple or identity is None or not agreed:
                return None
            if not base_absent and (base_pair != identity or cat.anilist_episode != ep):
                return None
            if not other_absent and (bridge_pair != identity or al.episode != ep):
                return None
            animap_missing |= base_absent
            bridge_missing |= other_absent
            continue
        if (base_pair != bridge_pair or cat.anilist_episode != al.episode):
            return None
        target = (mal.catalogue_id, mal.episode)
        if target in targets:
            return None
        targets.add(target)
        if identity is None:
            identity = bridge_pair
        simple = simple and identity == bridge_pair and al.episode == ep
        agreed += 1
    return SeasonCoverage(agreed, animap_covered, identity if simple else None)


def default_season_agrees(tvdb, season, rows, local, bridge, animap, *, requested_episode):
    coverage = season_coverage(tvdb, season, rows, local, bridge, animap)
    return coverage is not None and 1 <= requested_episode <= coverage.agreed


def anilist_tail_dates(tvdb, season, episode, rows, local, bridge, animap, client):
    """Supplement a missing AniBridge suffix, never a conflicting mapping."""
    from .anilist import MAX_SCHEDULE

    if client is None or not 1 <= episode <= MAX_SCHEDULE:
        return None
    coverage = season_coverage(tvdb, season, rows, local, bridge, animap)
    if (coverage is None or coverage.identity is None
            or not 1 <= coverage.agreed < episode <= coverage.animap_covered):
        return None
    al_id, mal_id = coverage.identity
    if (bridge.season_ids(tvdb, season, "anilist") != (al_id,)
            or bridge.season_ids(tvdb, season, "mal") != (mal_id,)):
        return None
    selected = sorted((r for r in rows if r["seasonNumber"] == season
                       and r["episodeNumber"] <= episode), key=lambda r: r["episodeNumber"])
    try:
        dates = tuple(date.fromisoformat(r["airDate"]) for r in selected)
    except (KeyError, ValueError, TypeError):
        return None
    if len(dates) != episode or not client.matches(al_id, mal_id, dates):
        return None
    return mal_id, dates


def resolve_owned_sonarr_context(video, database, bridge, animap, metadata, *,
                                 client_factory=None, allow_fallback=False, prefer_crosswalk=False,
                                 anilist=None):
    """Read the exact owning Sonarr instance; no default-instance substitution.

    This opt-in adapter is not yet registered as a runtime refiner. It uses
    official episode-list coordinates rather than the number of downloaded files.
    """
    owner = getattr(video, "arr_instance_id", None)
    series = getattr(video, "sonarrSeriesId", None)
    episode_id = getattr(video, "sonarrEpisodeId", None)
    tvdb = getattr(video, "series_tvdb_id", None)
    season = getattr(video, "season", None)
    episode = getattr(video, "episode", None)
    if (not all(_positive(v) for v in (owner, series, episode_id, tvdb))
            or not _positive(season, MAX_NUMBER) or not _positive(episode, MAX_NUMBER)):
        return None
    if client_factory is None:
        from arr_instances.resolution import client_for_instance
        client_factory = client_for_instance
    arr = client_factory(database, owner)
    if arr is None or arr.kind != "sonarr":
        return None
    try:
        response = arr.get(f"/api/v3/series/{series}")
        if response.status_code != 200:
            return None
        show = response.json()
        if (not isinstance(show, dict) or show.get("seriesType") not in (("anime", "standard") if prefer_crosswalk else ("anime",))
                or not _same_id(show.get("id"), series) or not _same_id(show.get("tvdbId"), tvdb)):
            return None
        response = arr.get("/api/v3/episode", params={"seriesId": series})
        if response.status_code != 200:
            return None
        rows = response.json()
        local = _season_context(show, rows, series, tvdb, season, episode, episode_id,
                                allow_standard=prefer_crosswalk)
        if local is None:
            return None
        row = next(item for item in rows if item["id"] == episode_id
                   and item["seasonNumber"] == season and item["episodeNumber"] == episode)
        official = None
        try:
            if _positive(row.get("tvdbId")) and isinstance(row.get("title"), str):
                official = OfficialEpisode(tvdb, season, episode, row["tvdbId"],
                                           row["title"], date.fromisoformat(row["airDate"]))
        except (KeyError, ValueError, TypeError):
            pass
        if (prefer_crosswalk or metadata is None) and official is not None and bridge is not None:
            target = bridge.resolve(tvdb, season, episode).mal
            title = next((t.strip() for t in local.titles if isinstance(t, str)
                          and 0 < len(t.strip()) <= 150 and t.isprintable()), None)
            if target.status == "CANDIDATE" and target.episode is not None and title:
                direct = AnimeSearchHint(tvdb, season, episode, target.episode.catalogue_id,
                                         target.episode.episode, title)
                if strict_crosswalk_agrees(official, direct, bridge, animap):
                    return OwnedAnimeResolution(direct, official)
                if default_season_agrees(tvdb, season, rows, local, bridge, animap,
                                         requested_episode=episode):
                    return OwnedAnimeResolution(direct, official, season_agreement=True)
                if metadata is None and show["seriesType"] == "anime":
                    return OwnedAnimeResolution(direct, official)
            elif (prefer_crosswalk and title and anilist is not None
                  and bridge_pair_absent(bridge.resolve(tvdb, season, episode))):
                tail = anilist_tail_dates(tvdb, season, episode, rows, local, bridge, animap, anilist)
                if tail is not None:
                    mal_id, dates = tail
                    hint = AnimeSearchHint(tvdb, season, episode, mal_id, episode, title)
                    return OwnedAnimeResolution(hint, official, anilist_dates=dates)
        # Standard is a Sonarr numbering mode, not proof of anime identity.
        # Admit it only through the verified crosswalk or bounded supplement above.
        if show["seriesType"] != "anime" or metadata is None:
            return None
        hint = resolve_search_hint(tvdb, season, episode, local, bridge, animap, metadata)
        if hint is None and allow_fallback and official is not None and bridge is not None:
            target = bridge.resolve(tvdb, season, episode).mal
            if target.status == "CANDIDATE" and target.episode is not None:
                mid, number = target.episode.catalogue_id, target.episode.episode
                evidence = metadata.get(mid).evidence
                if compare_mal_episode(official, evidence, mid, number)[0] == "CORROBORATED":
                    try:
                        titles = metadata.get_season(mid).titles
                    except JikanError:
                        # The episode identity is already corroborated. The
                        # title is only a discovery query; ANSI2 still checks
                        # the explicit MAL ID. Do not lose a valid candidate
                        # just because the richer metadata endpoint failed.
                        titles = local.titles
                    title = next((t.strip() for t in titles if isinstance(t, str)
                                  and 0 < len(t.strip()) <= 150 and t.isprintable()), None)
                    if title:
                        hint = AnimeSearchHint(tvdb, season, episode, mid, number, title)
        return OwnedAnimeResolution(hint, official) if hint is not None else None
    except (RequestException, ValueError, TypeError, OSError, JikanError):
        return None

def resolve_owned_sonarr_hint(video, database, bridge, animap, metadata, *, client_factory=None):
    """Compatibility entry point: cheap season candidate only."""
    result = resolve_owned_sonarr_context(
        video, database, bridge, animap, metadata, client_factory=client_factory)
    return result.hint if result is not None else None
