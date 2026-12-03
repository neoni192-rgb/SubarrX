"""Provider-neutral, search-only MAL coordinates; never a download grant."""
from dataclasses import dataclass

from .resolver import MAX_NUMBER, _integer
from .jikan import resolve_tvdb_season


@dataclass(frozen=True, slots=True)
class AnimeSearchHint:
    tvdb_series_id: int
    season: int
    episode: int
    mal_id: int
    mal_episode: int
    mal_title: str | None = None

    def __post_init__(self):
        _integer(self.tvdb_series_id)
        _integer(self.season, high=MAX_NUMBER)
        _integer(self.episode, high=MAX_NUMBER)
        _integer(self.mal_id)
        _integer(self.mal_episode, high=MAX_NUMBER)
        if self.mal_title is not None and (not isinstance(self.mal_title, str)
                or not 0 < len(self.mal_title.strip()) <= 150 or not self.mal_title.isprintable()):
            raise ValueError("Invalid catalogue search title")

    def for_video(self, video):
        """Keep host TVDB coordinates intact and reject a cross-episode hint."""
        actual = (video.get("series_tvdb_id"), video.get("season"), video.get("episode"))
        expected = (self.tvdb_series_id, self.season, self.episode)
        if (video.get("kind") != "episode" or any(type(x) is not int for x in actual)
                or actual != expected):
            return None
        payload = {"schema": 1, "purpose": "search_only", "method": "tvdb_season",
                "tvdb_series_id": self.tvdb_series_id, "season": self.season,
                "episode": self.episode, "mal_id": self.mal_id,
                "mal_episode": self.mal_episode}
        if self.mal_title is not None:
            payload["mal_title"] = self.mal_title
        return payload


def resolve_search_hint(series, season, episode, local, bridge, animap, client):
    """Use the cheap season path. Caller supplies owner-verified season metadata.

    None means escalate to existing detailed resolution, not guess a mapping.
    The returned hint has no AniList episode assertion or approval semantics.
    """
    _integer(series)
    _integer(season, low=0, high=MAX_NUMBER)
    _integer(episode, high=MAX_NUMBER)
    if season == 0 or episode > local.episode_count:
        return None
    match = resolve_tvdb_season(series, season, local, bridge, animap, client)
    mapped = match.episode(episode)
    if mapped is None:
        return None
    part = next(p for p in match.parts if p.first <= episode <= p.last)
    return AnimeSearchHint(series, season, episode, *mapped, mal_title=part.mal_title)
