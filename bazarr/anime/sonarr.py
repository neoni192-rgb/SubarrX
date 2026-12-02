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


def default_season_agrees(tvdb, season, rows, local, bridge, animap, *, requested_episode):
    """Require whole-season agreement or a verified, simple contiguous prefix.

    Only absent mappings at the tail can be skipped. Never admit an episode
    outside the agreed prefix, an ambiguous placement, or a conflicting ID.
    The local snapshots are consistency evidence, not independent sources.
    """
    if bridge is None or animap is None or not 1 <= local.episode_count <= 1000:
        return False
    selected = sorted((r for r in rows if r["seasonNumber"] == season),
                      key=lambda row: row["episodeNumber"])
    if ([row["episodeNumber"] for row in selected] != list(range(1, local.episode_count + 1))
            or not 1 <= requested_episode <= local.episode_count):
        return False
    ids = set()
    targets = set()
    identity = None
    simple = True
    missing_tail = False
    verified = 0
    for row in selected:
        eid, ep = row.get("tvdbId"), row["episodeNumber"]
        if not _positive(eid) or eid in ids:
            return False
        ids.add(eid)
        base = animap.catalogue_candidate(tvdb, season, ep, tvdb_episode_id=eid)
        other = bridge.resolve(tvdb, season, ep)
        al, mal = other.anilist.episode, other.mal.episode
        direct = (other.status == "CANDIDATE"
                  and other.anilist.status == other.mal.status == "CANDIDATE"
                  and al is not None and mal is not None)
        if base.status == "NOT_FOUND" and base.reason == "no_candidate_placement":
            # Only an unambiguous single catalogue with ordinary numbering
            # may use a missing suffix. Conflicting or competing tails fail.
            if not simple or identity is None or ep <= requested_episode:
                return False
            if direct:
                if ((al.catalogue_id, mal.catalogue_id) != identity
                        or al.episode != ep or mal.episode != ep):
                    return False
            elif not (other.status == "NOT_FOUND"
                      and other.reason == "incomplete_catalogue_pair"
                      and other.anilist.status == other.mal.status == "NOT_FOUND"
                      and al is None and mal is None):
                return False
            missing_tail = True
            continue
        if (missing_tail or base.status not in ("MAPPED", "CANDIDATE")
                or base.catalogue is None or not direct):
            return False
        if (base.catalogue.mal_ids != (mal.catalogue_id,)
                or (base.catalogue.anilist_id, base.catalogue.anilist_episode)
                != (al.catalogue_id, al.episode) or al.episode != mal.episode):
            return False
        target = (mal.catalogue_id, mal.episode)
        if target in targets:
            return False
        targets.add(target)
        if identity is None:
            identity = (al.catalogue_id, mal.catalogue_id)
        simple = (simple and identity == (al.catalogue_id, mal.catalogue_id)
                  and al.episode == ep and mal.episode == ep)
        verified += 1
    return requested_episode <= verified


def resolve_owned_sonarr_context(video, database, bridge, animap, metadata, *,
                                 client_factory=None, allow_fallback=False, prefer_crosswalk=False):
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
        # Standard is a Sonarr numbering mode, not proof of anime identity.
        # Admit it only through the explicit agreeing local crosswalk above.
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
