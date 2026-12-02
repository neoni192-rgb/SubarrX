"""Owner-scoped Sonarr metadata adapter for the cheap search path."""
from datetime import date

from requests import RequestException

from .resolver import MAX_NUMBER, MAX_ID
from .search_hint import resolve_search_hint
from .season import LocalSeason


def _positive(value, maximum=MAX_ID):
    return type(value) is int and 0 < value <= maximum


def _same_id(value, expected):
    return _positive(value) and value == expected


def _season_context(show, rows, series, tvdb, season, episode, episode_id):
    if (not isinstance(show, dict) or show.get("seriesType") != "anime"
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


def resolve_owned_sonarr_hint(video, database, bridge, animap, metadata, *, client_factory=None):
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
        if (not isinstance(show, dict) or show.get("seriesType") != "anime"
                or not _same_id(show.get("id"), series) or not _same_id(show.get("tvdbId"), tvdb)):
            return None
        response = arr.get("/api/v3/episode", params={"seriesId": series})
        if response.status_code != 200:
            return None
        local = _season_context(show, response.json(), series, tvdb, season, episode, episode_id)
        if local is None:
            return None
        return resolve_search_hint(tvdb, season, episode, local, bridge, animap, metadata)
    except (RequestException, ValueError, TypeError, OSError):
        return None
