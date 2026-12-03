"""Targeted AniList supplement: fake HTTP and real resolver policy."""
from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from anime.anilist import AniListScheduleClient, CACHE_TTL, MAX_BYTES
from anime.anibridge import BridgeTarget, BridgeEpisode, BridgeResolution
from anime.resolver import CatalogueEpisode, CatalogueResolution
from anime.runtime import AnimeRuntime, owner_key


AL = 195604
MAL = 61967
TVDB = 331753
START = date(2026, 10, 3)
DATES = tuple(START + timedelta(days=7 * i) for i in range(12))
NOW = datetime(2026, 12, 3, tzinfo=timezone.utc).timestamp()


def payload():
    return {"data": {"Media": {
        "id": AL, "idMal": MAL, "format": "TV", "status": "RELEASING",
        "episodes": None, "airingSchedule": {
            "pageInfo": {"hasNextPage": False},
            "nodes": [{"mediaId": AL, "episode": i, "airingAt": int(
                datetime.combine(day, datetime.min.time(), timezone.utc).timestamp()) + 50400}
                      for i, day in enumerate(DATES, 1)],
        },
    }}}


def response(data=None, *, status=200, raw=None, headers=None):
    r = Mock(status_code=status, headers=headers or {})
    r.__enter__ = Mock(return_value=r)
    r.__exit__ = Mock(return_value=False)
    r.iter_content.return_value = [json.dumps(data).encode() if raw is None else raw]
    return r


def client(*responses):
    session = Mock()
    session.post.side_effect = responses
    clock = [NOW]
    mono = [1000]
    c = AniListScheduleClient(session=session, clock=lambda: clock[0],
                              monotonic=lambda: mono[0])
    return c, session, clock, mono


def test_schedule_exact_prefix_and_cache():
    c, session, _, _ = client(response(payload()))
    assert c.matches(AL, MAL, DATES[:8])
    assert c.matches(AL, MAL, DATES[:9])
    assert not c.matches(AL, MAL, DATES[:10])  # Not yet aired.
    assert not c.matches(AL, MAL + 1, DATES[:9])
    assert not c.matches(AL, MAL, (*DATES[:8], DATES[9]))
    assert session.post.call_count == 1
    args, kw = session.post.call_args
    assert args == ("https://graphql.anilist.co",)
    assert kw["json"]["variables"] == {"id": AL}
    assert kw["allow_redirects"] is False
    assert kw["stream"] is True


def test_schedule_expiry_fail_closed_and_rate_limit():
    c, session, _, mono = client(response(payload()), response(status=429, headers={"Retry-After": "120"}),
                                 response(payload()))
    assert c.matches(AL, MAL, DATES[:9])
    mono[0] += CACHE_TTL
    assert not c.matches(AL, MAL, DATES[:9])
    mono[0] += 119
    assert not c.matches(AL, MAL, DATES[:9])
    assert session.post.call_count == 2
    mono[0] += 1
    assert c.matches(AL, MAL, DATES[:9])
    assert session.post.call_count == 3


@pytest.mark.parametrize("problem", [
    "wrong_id", "wrong_mal", "movie", "unaired", "pagination", "duplicate_episode",
    "duplicate_date", "hole", "bad_media", "count", "errors", "oversize",
    "duplicate_json", "bad_json", "http_error", "timeout",
])
def test_bad_schedule_rejected(problem):
    data = payload()
    media = data["data"]["Media"]
    schedule = media["airingSchedule"]
    nodes = schedule["nodes"]
    if problem == "wrong_id":
        media["id"] += 1
    elif problem == "wrong_mal":
        media["idMal"] += 1
    elif problem == "movie":
        media["format"] = "MOVIE"
    elif problem == "unaired":
        media["status"] = "NOT_YET_RELEASED"
    elif problem == "pagination":
        schedule["pageInfo"]["hasNextPage"] = True
    elif problem == "duplicate_episode":
        nodes[7]["episode"] = 7
    elif problem == "duplicate_date":
        nodes[7]["airingAt"] = nodes[6]["airingAt"]
    elif problem == "hole":
        nodes.pop(4)
    elif problem == "bad_media":
        nodes[7]["mediaId"] += 1
    elif problem == "count":
        media["episodes"] = 7
    elif problem == "errors":
        data["errors"] = [{"message": "partial response"}]
    r = response(data)
    if problem == "oversize":
        r = response(raw=b" " * (MAX_BYTES + 1))
    elif problem == "duplicate_json":
        r = response(raw=b'{"data": {}, "data": {}}')
    elif problem == "bad_json":
        r = response(raw=b"{")
    elif problem == "http_error":
        r = response(status=503)
    elif problem == "timeout":
        r = requests.Timeout()
    c, _, _, _ = client(r)
    assert not c.matches(AL, MAL, DATES[:9])


def runtime_fixture(episode, *, problem=None, schedule=True, series_type="anime"):
    show = dict(id=21, tvdbId=TVDB, seriesType=series_type,
                title="Black Clover", alternateTitles=[])
    rows = [
        dict(id=100 + i, seriesId=21, seasonNumber=2, episodeNumber=i,
             tvdbId=900 + i, title="Story", airDate=(START + timedelta(days=7 * (i-1))).isoformat())
        for i in range(1, 14)
    ]
    if problem == "duplicate_id":
        rows[10]["tvdbId"] = rows[0]["tvdbId"]
    if problem == "wrong_date":
        rows[7]["airDate"] = "2026-11-22"
    arr = Mock(kind="sonarr")
    arr.get.side_effect = lambda path, **kwargs: Mock(
        status_code=200, json=Mock(return_value=rows if path.endswith("/episode") else show))
    factory = Mock(return_value=arr)
    bridge = Mock()
    bridge.season_ids.side_effect = lambda tv, season, provider: (
        (AL, AL + 1) if provider == "anilist" and problem == "competing_identity"
        else (AL,) if provider == "anilist" else (MAL,))

    def bridge_result(tv, season, ep):
        if ep > 7 and not (problem == "bridge_hole" and ep == 10):
            if problem == "partial_pair" and ep == 8:
                return BridgeResolution("NOT_FOUND", "incomplete_catalogue_pair", "sha",
                                        BridgeTarget("CANDIDATE", BridgeEpisode(AL, ep)),
                                        BridgeTarget("NOT_FOUND"))
            if problem == "unsupported" and ep == 8:
                return BridgeResolution("UNSUPPORTED", "complex_or_unmapped_range", "sha",
                                        BridgeTarget("UNSUPPORTED"), BridgeTarget("UNSUPPORTED"))
            return BridgeResolution("NOT_FOUND", "incomplete_catalogue_pair", "sha",
                                    BridgeTarget("NOT_FOUND"), BridgeTarget("NOT_FOUND"))
        number = ep + 1 if problem == "offset" else ep
        return BridgeResolution("CANDIDATE", "direct", "sha",
                                BridgeTarget("CANDIDATE", BridgeEpisode(AL, number)),
                                BridgeTarget("CANDIDATE", BridgeEpisode(MAL, number)))

    bridge.resolve.side_effect = bridge_result
    animap = Mock()
    animap.resolve_catalogue.return_value = CatalogueResolution(
        "AMBIGUOUS", "default_season_placement", "sha")

    def candidate(tv, season, ep, *, tvdb_episode_id):
        if tvdb_episode_id != 900 + ep or (problem == "tvdb_conflict" and ep == 9):
            return CatalogueResolution("CONFLICT", "candidate_tvdb_episode_id_mismatch", "sha")
        if ep > 12 or (problem == "animap_hole" and ep == 8):
            return CatalogueResolution("NOT_FOUND", "no_candidate_placement", "sha")
        if problem == "ambiguous" and ep == 8:
            return CatalogueResolution("AMBIGUOUS", "multiple_candidate_placements", "sha")
        number = ep + 1 if problem == "offset" else ep
        mid = MAL + 1 if problem == "tail_conflict" and ep == 10 else MAL
        return CatalogueResolution("CANDIDATE", "requires_episode_corroboration", "sha",
                                   catalogue=CatalogueEpisode(AL, number, (mid,)))

    animap.catalogue_candidate.side_effect = candidate
    c, session, _, _ = client(response(payload()))
    rt = AnimeRuntime(bridge, animap, None, None, client_factory=factory,
                      anilist=c if schedule else None)
    video = SimpleNamespace(arr_instance_id=7, sonarrSeriesId=21, sonarrEpisodeId=100+episode,
                            series_tvdb_id=TVDB, season=2, episode=episode)
    return rt, video, rows, session


@pytest.mark.parametrize("episode", [1, 7])
def test_shorter_bridge_does_not_block_agreed_prefix(episode):
    rt, video, _, session = runtime_fixture(episode)
    ctx = rt.resolve(video)
    assert ctx.season_agreement and rt.verify(ctx)
    assert not ctx.anilist_dates
    session.post.assert_not_called()


@pytest.mark.parametrize("series_type", ["anime", "standard"])
@pytest.mark.parametrize("episode", [8, 9])
def test_shorter_bridge_tail_verified_only_by_schedule(episode, series_type):
    rt, video, rows, session = runtime_fixture(episode, series_type=series_type)
    ctx = rt.resolve(video)
    assert ctx.anilist_dates == DATES[:episode] and not ctx.season_agreement
    assert (ctx.hint.mal_id, ctx.hint.mal_episode) == (MAL, episode)
    assert rt.verify(ctx)
    assert rt.revalidate(owner_key(video), ctx.hint, ctx.official) == ctx
    assert session.post.call_count == 1
    rows[0]["airDate"] = "2026-10-04"
    assert rt.revalidate(owner_key(video), ctx.hint, ctx.official) is None


@pytest.mark.parametrize("problem", ["duplicate_id", "wrong_date", "competing_identity",
                                     "partial_pair", "unsupported", "bridge_hole", "animap_hole",
                                     "tvdb_conflict", "ambiguous", "offset", "tail_conflict"])
def test_tail_conflicts_are_not_overridden(problem):
    rt, video, _, session = runtime_fixture(9, problem=problem)
    assert not rt.verify(rt.resolve(video))
    if problem != "wrong_date":
        session.post.assert_not_called()


@pytest.mark.parametrize("problem", ["duplicate_id", "partial_pair", "unsupported",
                                     "bridge_hole", "animap_hole", "tvdb_conflict",
                                     "ambiguous", "offset", "tail_conflict"])
def test_conflicting_tail_still_blocks_default_prefix(problem):
    rt, video, _, session = runtime_fixture(7, problem=problem)
    assert not rt.verify(rt.resolve(video))
    session.post.assert_not_called()


@pytest.mark.parametrize("episode,enabled", [(8, False), (10, True), (13, True)])
def test_missing_or_unpublished_episode_remains_unverified(episode, enabled):
    rt, video, _, session = runtime_fixture(episode, schedule=enabled)
    assert not rt.verify(rt.resolve(video))
    if not enabled or episode == 13:
        session.post.assert_not_called()


def test_explicit_config_opt_in(monkeypatch):
    from anime.runtime import configured_runtime

    monkeypatch.setenv("SUBARRX_ANIME_RESOLVER_ENABLED", "1")
    monkeypatch.setenv("SUBARRX_ANIME_RESOLVER_DIR", "/snapshots")
    monkeypatch.setenv("SUBARRX_ANIBRIDGE_SHA256", "bridge")
    monkeypatch.setenv("SUBARRX_ANIMAP_SHA256", "animap")
    monkeypatch.delenv("SUBARRX_ANIME_JIKAN_URL", raising=False)
    monkeypatch.setenv("SUBARRX_ANIME_ANILIST_ENABLED", "1")
    loader = Mock()
    monkeypatch.setattr("anime.runtime._load_runtime", loader)
    configured_runtime()
    loader.assert_called_once_with("/snapshots", "bridge", "animap", None, True)
