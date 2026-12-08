"""Jikan client/cache regression tests; fake HTTP, real temporary files."""
from datetime import date
import json
from unittest.mock import Mock

import pytest
import requests

from anime.jikan import (JikanEpisodeClient, JikanError, JikanUnavailable, MalFallbackClient,
                         configured_mal_client, POSITIVE_TTL, EMPTY_TTL)


def ep(number, title="Episode title", aired="2026-10-05T00:00:00+00:00"):
    return {"mal_id": number, "title": title, "title_japanese": None,
            "title_romanji": None, "aired": aired}


def page(rows, last=1, more=False):
    return {"pagination": {"last_visible_page": last, "has_next_page": more}, "data": rows}


def response(data=None, *, status=200, raw=None, headers=None):
    r = Mock()
    r.status_code = status
    r.headers = headers or {}
    r.__enter__ = Mock(return_value=r)
    r.__exit__ = Mock(return_value=False)
    r.iter_content.return_value = [json.dumps(data).encode() if raw is None else raw]
    return r


def client(tmp_path, responses, **kwargs):
    session = Mock()
    session.get.side_effect = responses
    kwargs.setdefault("clock", lambda: 1000000)
    kwargs.setdefault("sleep", lambda _: None)
    return JikanEpisodeClient("http://127.0.0.1:8080", tmp_path, session=session, **kwargs), session


def test_complete_pagination_and_disk_reuse(tmp_path):
    c, session = client(tmp_path, [response(page([ep(1)], 2, True)),
                                   response(page([ep(2)], 2))])
    first = c.get(123)
    assert not first.cache_hit
    assert first.evidence.complete
    assert first.evidence.episodes[0].air_date == date(2026, 10, 5)
    assert [r.number for r in first.evidence.episodes] == [1, 2]
    assert session.get.call_count == 2
    assert session.get.call_args.kwargs["allow_redirects"] is False
    assert session.get.call_args.kwargs["params"] == {"page": 2}
    other, second_session = client(tmp_path, [])
    second = other.get(123)
    assert second.cache_hit
    assert second.evidence == first.evidence
    second_session.get.assert_not_called()


@pytest.mark.parametrize("rows,ttl", [([ep(1)], POSITIVE_TTL), ([], EMPTY_TTL)])
def test_expiry_and_no_stale_fallback(tmp_path, rows, ttl):
    now = [1000000]
    c, session = client(tmp_path, [response(page(rows)), response(status=503)],
                        clock=lambda: now[0])
    c.get(123)
    now[0] += ttl - 1
    assert c.get(123).cache_hit
    now[0] += 1
    with pytest.raises(JikanError):
        c.get(123)
    assert session.get.call_count == 2


def test_cache_source_identity(tmp_path):
    c, _ = client(tmp_path, [response(page([ep(1)]))])
    c.get(123)
    session = Mock()
    session.get.return_value = response(page([ep(2)]))
    other = JikanEpisodeClient("http://127.0.0.1:8081", tmp_path, session=session,
                               clock=lambda: 1000000)
    assert not other.get(123).cache_hit
    assert other.get(123).evidence.episodes[0].number == 2


@pytest.mark.parametrize("responses", [
    [response(status=302)],
    [response(status=429)],
    [response(page([ep(1)], 2, True)), response(status=503)],
    [response(page([ep(1)], 2, True)), response(page([ep(1)], 2))],
    [response(page([ep(1)], 2, True)), response(page([ep(2)], 3, True))],
    [response(page([ep(1)], 1, True))],
    [response(page([ep(1)], 21, True))],
    [response(page([ep(True)]))],
    [response(page([ep(1, aired="not a date")]))],
    [response(page([ep(2), ep(1)]))],
    [response(raw=b'{"data":[],"data":[]}')],
    [response(raw=b'x' * (2 * 1024 * 1024 + 1))],
    [requests.Timeout()],
])
def test_bad_fetch_not_cached(tmp_path, responses):
    c, _ = client(tmp_path, responses)
    with pytest.raises(JikanError):
        c.get(123)
    assert not list(tmp_path.rglob("*.json"))


def test_corrupt_cache_refetch(tmp_path):
    c, session = client(tmp_path, [response(page([ep(1)])), response(page([ep(2)]))])
    c.get(123)
    c._path(123).write_bytes(b"bad")
    assert c.get(123).evidence.episodes[0].number == 2
    assert session.get.call_count == 2


def test_future_timestamp_refetch(tmp_path):
    now = [1000000]
    c, session = client(tmp_path, [response(page([ep(1)])), response(page([ep(2)]))],
                        clock=lambda: now[0])
    c.get(123)
    now[0] -= 1
    assert not c.get(123).cache_hit
    assert session.get.call_count == 2


def test_atomic_replace_failure_preserves_previous_cache(tmp_path, monkeypatch):
    now = [1000000]
    c, _ = client(tmp_path, [response(page([ep(1)])), response(page([ep(2)]))],
                  clock=lambda: now[0])
    c.get(123)
    previous = c._path(123).read_bytes()
    now[0] += POSITIVE_TTL

    def fail(*_args):
        raise OSError("replace failed")

    monkeypatch.setattr("anime.jikan.os.replace", fail)
    with pytest.raises(JikanError):
        c.get(123)
    assert c._path(123).read_bytes() == previous
    assert not list(tmp_path.rglob("*.tmp"))


@pytest.mark.parametrize("url", ["file:///tmp", "http://user:pass@host", "http://host/?x=1",
                                 "http://host/#x", "http://host/../x", "http://host:99999",
                                 "http://host\\bad"])
def test_invalid_endpoint(url, tmp_path):
    with pytest.raises(ValueError):
        JikanEpisodeClient(url, tmp_path)


@pytest.mark.parametrize("mid", [True, -1, 0, "123"])
def test_invalid_mal_id(tmp_path, mid):
    c, session = client(tmp_path, [])
    with pytest.raises(ValueError):
        c.get(mid)
    session.get.assert_not_called()



def season_response(mid=123, **changes):
    data = {"mal_id": mid, "titles": [{"title": "Example Anime"}],
            "year": 2025, "episodes": 12, "type": "TV", "relations": []}
    data.update(changes)
    return response({"data": data})


def test_season_metadata_by_id_and_cache(tmp_path):
    c, session = client(tmp_path, [season_response()])
    out = c.get_season(123)
    assert out.mal_id == 123 and out.episodes == 12
    assert c.get_season(123) == out
    assert session.get.call_count == 1
    assert session.get.call_args.args[0].endswith("/v4/anime/123/full")
    assert session.get.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("changes", [
    {"mid": 999}, {"episodes": True}, {"titles": []}, {"year": True},
    {"relations": None}, {"type": None},
])
def test_bad_season_metadata(tmp_path, changes):
    c, _ = client(tmp_path, [season_response(**changes)])
    with pytest.raises(JikanError):
        c.get_season(123)


def test_tvdb_fast_path_no_episode_requests(tmp_path):
    from anime.jikan import resolve_tvdb_season
    from anime.season import LocalSeason
    bridge = Mock()
    bridge.season_ids.side_effect = [(123,), (456,)]
    c, session = client(tmp_path, [season_response()])
    out = resolve_tvdb_season(42, 1, LocalSeason(("Example Anime",), 2025, 12, True),
                              bridge, None, c)
    assert out.episode(12) == (123, 12)
    assert session.get.call_count == 1


def test_tvdb_fast_path_unavailable_competing_id(tmp_path):
    from anime.jikan import resolve_tvdb_season
    from anime.season import LocalSeason
    bridge = Mock()
    bridge.season_ids.side_effect = [(123, 124), ()]
    c, session = client(tmp_path, [season_response(), response(status=500)])
    out = resolve_tvdb_season(42, 1, LocalSeason(("Example Anime",), 2025, 12, True),
                              bridge, None, c)
    assert out.status == "UNAVAILABLE"
    assert out.episode(1) is None
    assert session.get.call_count == 2


def test_tvdb_fast_path_without_ids(tmp_path):
    from anime.jikan import resolve_tvdb_season
    from anime.season import LocalSeason
    c, session = client(tmp_path, [])
    out = resolve_tvdb_season(42, 1, LocalSeason(("Example Anime",), 2025, 12, True),
                              None, None, c)
    assert out.status == "NOT_FOUND"
    session.get.assert_not_called()



def test_resolve_search_hint_matches_only_original_video(tmp_path):
    from anime.search_hint import resolve_search_hint
    from anime.season import LocalSeason
    bridge = Mock()
    bridge.season_ids.side_effect = [(123,), (456,)]
    c, session = client(tmp_path, [season_response()])
    local = LocalSeason(("Example Anime",), 2025, 12, True)
    hint = resolve_search_hint(42, 2, 12, local, bridge, None, c)
    video = {"kind": "episode", "series_tvdb_id": 42, "season": 2, "episode": 12}
    assert hint.for_video(video) == {
        "schema": 1, "purpose": "search_only", "method": "tvdb_season",
        "tvdb_series_id": 42, "season": 2, "episode": 12, "mal_id": 123,
        "mal_episode": 12, "mal_title": "Example Anime"}
    for change in ({"series_tvdb_id": 43}, {"season": 1}, {"episode": 11},
                   {"kind": "movie"}, {"episode": "12"}):
        assert hint.for_video(dict(video, **change)) is None
    assert session.get.call_count == 1


def test_resolve_search_hint_split_cour(tmp_path):
    from anime.search_hint import resolve_search_hint
    from anime.season import LocalSeason
    bridge = Mock()
    bridge.season_ids.side_effect = [(123, 124), ()]
    c, session = client(tmp_path, [
        season_response(relations=[{"relation": "Sequel", "entry": [
            {"type": "anime", "mal_id": 124}]}]),
        season_response(mid=124, titles=[{"title": "Second part"}], year=2026)])
    hint = resolve_search_hint(42, 2, 15, LocalSeason(("Example Anime",), 2025, 24, True),
                               bridge, None, c)
    assert (hint.episode, hint.mal_id, hint.mal_episode) == (15, 124, 3)
    assert hint.mal_title == "Second part"
    assert session.get.call_count == 2


def test_resolve_search_hint_missing_never_guesses(tmp_path):
    from anime.search_hint import resolve_search_hint
    from anime.season import LocalSeason
    c, session = client(tmp_path, [])
    local = LocalSeason(("Example Anime",), 2025, 12, True)
    assert resolve_search_hint(42, 2, 1, local, None, None, c) is None
    assert resolve_search_hint(42, 0, 1, local, None, None, c) is None
    assert resolve_search_hint(42, 2, 13, local, None, None, c) is None
    session.get.assert_not_called()



def _sonarr_fixture():
    from types import SimpleNamespace
    video = SimpleNamespace(arr_instance_id=7, sonarrSeriesId=21, sonarrEpisodeId=112,
                            series_tvdb_id=42, season=2, episode=12)
    show = {"id": 21, "tvdbId": 42, "seriesType": "anime", "title": "Example Anime"}
    rows = [{"id": 100 + i, "seriesId": 21, "seasonNumber": 2, "episodeNumber": i,
             "airDate": "2025-01-02"} for i in range(1, 13)]
    arr = Mock(kind="sonarr")
    factory = Mock(return_value=arr)
    return video, show, rows, arr, factory


def test_owner_scoped_sonarr_fast_path(tmp_path):
    from anime.sonarr import resolve_owned_sonarr_hint
    video, show, rows, arr, factory = _sonarr_fixture()
    arr.get.side_effect = [Mock(status_code=200, json=Mock(return_value=show)),
                           Mock(status_code=200, json=Mock(return_value=rows))]
    bridge = Mock()
    bridge.season_ids.side_effect = [(123,), ()]
    c, session = client(tmp_path, [season_response()])
    db = object()
    out = resolve_owned_sonarr_hint(video, db, bridge, None, c, client_factory=factory)
    factory.assert_called_once_with(db, 7)
    assert arr.get.call_args_list[0].args == ("/api/v3/series/21",)
    assert arr.get.call_args_list[1].kwargs == {"params": {"seriesId": 21}}
    assert (out.mal_id, out.mal_episode, out.mal_title) == (123, 12, "Example Anime")
    assert session.get.call_count == 1


@pytest.mark.parametrize("problem", ["no_owner", "wrong_tvdb", "wrong_episode",
                                      "duplicate", "non_anime", "gap", "bad_date"])
def test_sonarr_fast_path_refuses_inconsistent_context(tmp_path, problem):
    from anime.sonarr import resolve_owned_sonarr_hint
    video, show, rows, arr, factory = _sonarr_fixture()
    if problem == "no_owner":
        video.arr_instance_id = None
    elif problem == "wrong_tvdb":
        show["tvdbId"] = 43
    elif problem == "wrong_episode":
        video.sonarrEpisodeId = 999
    elif problem == "duplicate":
        rows.append(dict(rows[0]))
    elif problem == "non_anime":
        show["seriesType"] = "standard"
    elif problem == "gap":
        rows.pop(4)
    elif problem == "bad_date":
        rows[0]["airDate"] = None
    arr.get.side_effect = [Mock(status_code=200, json=Mock(return_value=show)),
                           Mock(status_code=200, json=Mock(return_value=rows))]
    c, session = client(tmp_path, [])
    assert resolve_owned_sonarr_hint(video, object(), None, None, c, client_factory=factory) is None
    session.get.assert_not_called()
    if problem == "no_owner":
        factory.assert_not_called()



def test_anime_runtime_verified_and_revalidation(monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from anime.runtime import AnimeRuntime, owner_key, configured_runtime, manual_map_blocks_hint
    from anime.search_hint import AnimeSearchHint
    from anime.corroboration import OfficialEpisode, MalEpisode, MalEpisodeList
    from anime.sonarr import OwnedAnimeResolution
    from anime.anibridge import BridgeTarget, BridgeEpisode

    monkeypatch.delenv("SUBARRX_ANIME_RESOLVER_ENABLED", raising=False)
    assert configured_runtime() is None
    video = SimpleNamespace(arr_instance_id=7, sonarrSeriesId=21, sonarrEpisodeId=112,
                            series_tvdb_id=42, season=2, episode=12)
    hint = AnimeSearchHint(42, 2, 12, 123, 12, "Example Anime")
    d = date(2025, 1, 2)
    official = OfficialEpisode(42, 2, 12, 900, "A story", d)
    context = OwnedAnimeResolution(hint, official)
    bridge = Mock()
    bridge.resolve.return_value.mal = BridgeTarget("CANDIDATE", BridgeEpisode(123, 12))
    metadata = Mock()
    metadata.get.return_value.evidence = MalEpisodeList(123, (MalEpisode(12, ("A story",), d),), True)
    runtime = AnimeRuntime(bridge, None, metadata, None)
    monkeypatch.setattr(runtime, "resolve", lambda video: context)
    assert runtime.verify(context)
    assert runtime.revalidate(owner_key(video), hint, official) == context
    assert runtime.revalidate(owner_key(video), hint, OfficialEpisode(42, 2, 12, 901, "A story", d)) is None
    bridge.resolve.return_value.mal = BridgeTarget("CANDIDATE", BridgeEpisode(123, 13))
    assert not runtime.verify(context)
    assert manual_map_blocks_hint({"maps_json": "invalid"}, video)
    assert manual_map_blocks_hint({"maps_json": '[{"tvdb_series_id":"00042","season":2}]'}, video)
    assert not manual_map_blocks_hint({"maps_json": '[{"tvdb_series_id":42,"season":1}]'}, video)



def test_owned_sonarr_fallback_only_when_fast_path_fails():
    from datetime import date
    from anime.sonarr import resolve_owned_sonarr_context
    from anime.anibridge import BridgeTarget, BridgeEpisode
    from anime.corroboration import MalEpisode, MalEpisodeList
    from anime.season import MalSeason

    video, show, rows, arr, factory = _sonarr_fixture()
    rows[-1].update(tvdbId=900, title="A story")
    arr.get.side_effect = [Mock(status_code=200, json=Mock(return_value=show)),
                           Mock(status_code=200, json=Mock(return_value=rows))]
    bridge = Mock()
    bridge.season_ids.return_value = ()
    bridge.resolve.return_value.mal = BridgeTarget("CANDIDATE", BridgeEpisode(123, 3))
    metadata = Mock()
    metadata.get.return_value.evidence = MalEpisodeList(
        123, (MalEpisode(3, ("A story",), date(2025, 1, 2)),), True)
    metadata.get_season.return_value = MalSeason(123, ("Second part",), 2025, 12, "TV")
    result = resolve_owned_sonarr_context(video, None, bridge, None, metadata,
                                          client_factory=factory, allow_fallback=True)
    assert result is not None
    assert (result.hint.mal_id, result.hint.mal_episode, result.hint.mal_title) == (123, 3, "Second part")
    metadata.get.assert_called_once_with(123)



def test_verified_episode_fallback_survives_unavailable_full_metadata():
    from anime.sonarr import resolve_owned_sonarr_context
    from anime.anibridge import BridgeTarget, BridgeEpisode
    from anime.corroboration import MalEpisode, MalEpisodeList

    video, show, rows, arr, factory = _sonarr_fixture()
    rows[-1].update(tvdbId=900, title="A story")
    arr.get.side_effect = [Mock(status_code=200, json=Mock(return_value=show)),
                           Mock(status_code=200, json=Mock(return_value=rows))]
    bridge = Mock()
    bridge.season_ids.side_effect = [(123,), ()]
    bridge.resolve.return_value.mal = BridgeTarget("CANDIDATE", BridgeEpisode(123, 3))
    metadata = Mock()
    metadata.get_season.side_effect = JikanError("unavailable")
    metadata.get.return_value.evidence = MalEpisodeList(
        123, (MalEpisode(3, ("A story",), date(2025, 1, 2)),), True)
    result = resolve_owned_sonarr_context(video, None, bridge, None, metadata,
                                          client_factory=factory, allow_fallback=True)
    assert result is not None
    assert (result.hint.mal_id, result.hint.mal_episode, result.hint.mal_title) == (123, 3, "Example Anime")
    metadata.get.assert_called_once_with(123)



def test_runtime_without_jikan_uses_strict_local_mapping(monkeypatch):
    from anime.runtime import AnimeRuntime, configured_runtime, owner_key
    from anime.anibridge import BridgeTarget, BridgeEpisode, BridgeResolution
    from anime.resolver import CatalogueEpisode, CatalogueResolution

    video, show, rows, arr, factory = _sonarr_fixture()
    rows[-1].update(tvdbId=900, title="A story")
    arr.get.side_effect = lambda path, **kwargs: Mock(
        status_code=200, json=Mock(return_value=rows if path.endswith("/episode") else show))
    bridge = Mock()
    bridge.resolve.return_value = BridgeResolution(
        "CANDIDATE", "direct", "sha", BridgeTarget("CANDIDATE", BridgeEpisode(456, 3)),
        BridgeTarget("CANDIDATE", BridgeEpisode(123, 3)))
    animap = Mock()
    animap.resolve_catalogue.return_value = CatalogueResolution(
        "MAPPED", "single_catalogue_part", "sha", catalogue=CatalogueEpisode(456, 3, (123,)))
    runtime = AnimeRuntime(bridge, animap, None, None, client_factory=factory)
    context = runtime.resolve(video)
    assert context is not None
    assert (context.hint.mal_id, context.hint.mal_episode, context.hint.mal_title) == (123, 3, "Example Anime")
    assert runtime.verify(context)
    assert runtime.revalidate(owner_key(video), context.hint, context.official) == context
    assert animap.resolve_catalogue.call_args.kwargs == {"tvdb_episode_id": 900}
    # A default placement or a different catalogue coordinate is not enough.
    animap.resolve_catalogue.return_value = CatalogueResolution(
        "CANDIDATE", "default", "sha", catalogue=CatalogueEpisode(456, 3, (123,)))
    assert not runtime.verify(context)
    animap.resolve_catalogue.return_value = CatalogueResolution(
        "MAPPED", "single_catalogue_part", "sha", catalogue=CatalogueEpisode(456, 4, (123,)))
    assert not runtime.verify(context)
    animap.resolve_catalogue.return_value = CatalogueResolution(
        "MAPPED", "single_catalogue_part", "sha", catalogue=CatalogueEpisode(456, 3, (123,)))
    optional = Mock()
    runtime.metadata = optional
    assert runtime.resolve(video) == context
    assert runtime.verify(context)
    optional.get.assert_not_called()
    optional.get_season.assert_not_called()
    monkeypatch.setenv("SUBARRX_ANIME_RESOLVER_ENABLED", "1")
    monkeypatch.setenv("SUBARRX_ANIME_RESOLVER_DIR", "/snapshots")
    monkeypatch.setenv("SUBARRX_ANIBRIDGE_SHA256", "bridge")
    monkeypatch.setenv("SUBARRX_ANIMAP_SHA256", "animap")
    monkeypatch.delenv("SUBARRX_ANIME_JIKAN_URL", raising=False)
    loader = Mock(return_value=runtime)
    monkeypatch.setattr("anime.runtime._load_runtime", loader)
    assert configured_runtime() is runtime
    loader.assert_called_once_with("/snapshots", "bridge", "animap", None)



@pytest.mark.parametrize("problem", [None, "missing_id", "duplicate_id", "wrong_id",
                                      "different_part", "different_number", "unknown_part",
                                      "duplicate_target"])
def test_default_season_local_agreement_without_jikan(problem):
    from anime.runtime import AnimeRuntime, owner_key
    from anime.anibridge import BridgeTarget, BridgeEpisode, BridgeResolution
    from anime.resolver import CatalogueEpisode, CatalogueResolution

    video, show, rows, arr, factory = _sonarr_fixture()
    for row in rows:
        row.update(tvdbId=900 + row["episodeNumber"], title="A story")
    if problem == "missing_id":
        rows[1].pop("tvdbId")
    if problem == "duplicate_id":
        rows[1]["tvdbId"] = rows[0]["tvdbId"]
    arr.get.side_effect = lambda path, **kwargs: Mock(
        status_code=200, json=Mock(return_value=rows if path.endswith("/episode") else show))
    bridge = Mock()

    def bridge_result(tvdb, season, ep):
        number = 1 if problem == "duplicate_target" and ep == 2 else ep
        return BridgeResolution(
            "CANDIDATE", "direct", "sha", BridgeTarget("CANDIDATE", BridgeEpisode(456, number)),
            BridgeTarget("CANDIDATE", BridgeEpisode(123, number)))

    bridge.resolve.side_effect = bridge_result
    animap = Mock()
    animap.resolve_catalogue.return_value = CatalogueResolution(
        "AMBIGUOUS", "default_season_placement", "sha")

    def candidate(tvdb, season, ep, *, tvdb_episode_id):
        assert tvdb_episode_id == 900 + ep
        if problem in ("wrong_id", "unknown_part") and ep == 2:
            return CatalogueResolution("CONFLICT" if problem == "wrong_id" else "AMBIGUOUS",
                                       problem, "sha")
        mid = 999 if problem == "different_part" and ep == 2 else 123
        number = 1 if problem == "duplicate_target" and ep == 2 else ep
        if problem == "different_number" and ep == 2:
            number += 1
        return CatalogueResolution("CANDIDATE", "requires_episode_corroboration", "sha",
                                   catalogue=CatalogueEpisode(456, number, (mid,)))

    animap.catalogue_candidate.side_effect = candidate
    runtime = AnimeRuntime(bridge, animap, None, None, client_factory=factory)
    context = runtime.resolve(video)
    assert context is not None
    assert runtime.verify(context) is (problem is None)
    if problem is None:
        assert context.season_agreement
        assert runtime.revalidate(owner_key(video), context.hint, context.official) == context
        rows[1]["tvdbId"] = rows[0]["tvdbId"]
        assert runtime.revalidate(owner_key(video), context.hint, context.official) is None



@pytest.mark.parametrize("series_type,total,covered,episode,tail_bridge,problem,expected", [
    ("standard", 170, 170, 92, False, None, True),
    ("anime", 24, 12, 8, False, None, True),
    ("anime", 25, 12, 9, True, None, True),
    ("anime", 25, 12, 13, True, None, False),
    ("standard", 24, 0, 8, False, None, False),
    ("anime", 24, 12, 8, False, "hole", False),
    ("anime", 24, 12, 8, True, "tail_conflict", False),
    ("anime", 24, 12, 8, True, "tail_other_catalogue", False),
    ("anime", 24, 12, 8, True, "tail_duplicate_id", False),
    ("anime", 24, 12, 8, True, "tail_ambiguous", False),
    ("anime", 24, 12, 8, False, "prefix_offset", False),
    ("daily", 24, 24, 8, True, None, False),
])
def test_local_crosswalk_long_and_incomplete_seasons(
        series_type, total, covered, episode, tail_bridge, problem, expected):
    from anime.runtime import AnimeRuntime, owner_key
    from anime.anibridge import BridgeTarget, BridgeEpisode, BridgeResolution
    from anime.resolver import CatalogueEpisode, CatalogueResolution

    video, show, rows, arr, factory = _sonarr_fixture()
    show["seriesType"] = series_type
    video.episode = episode
    video.sonarrEpisodeId = 100 + episode
    rows[:] = [
        dict(id=100 + i, seriesId=21, seasonNumber=2, episodeNumber=i,
             tvdbId=900 + i, title="Story", airDate="2025-01-02")
        for i in range(1, total + 1)
    ]
    if problem == "tail_duplicate_id":
        rows[-1]["tvdbId"] = rows[0]["tvdbId"]
    arr.get.side_effect = lambda path, **kwargs: Mock(
        status_code=200, json=Mock(return_value=rows if path.endswith("/episode") else show))
    bridge = Mock()

    def bridge_result(tvdb, season, ep):
        if ep > covered and not tail_bridge:
            return BridgeResolution("NOT_FOUND", "incomplete_catalogue_pair", "sha",
                                    BridgeTarget("NOT_FOUND", None),
                                    BridgeTarget("NOT_FOUND", None))
        number = ep + 1 if problem == "prefix_offset" else ep
        mid = 999 if problem == "tail_other_catalogue" and ep > covered else 123
        return BridgeResolution("CANDIDATE", "direct", "sha",
                                BridgeTarget("CANDIDATE", BridgeEpisode(456, number)),
                                BridgeTarget("CANDIDATE", BridgeEpisode(mid, number)))

    bridge.resolve.side_effect = bridge_result
    animap = Mock()
    animap.resolve_catalogue.return_value = CatalogueResolution(
        "AMBIGUOUS", "default_season_placement", "sha")

    def candidate(tvdb, season, ep, *, tvdb_episode_id):
        if tvdb_episode_id != 900 + ep or (problem == "tail_conflict" and ep > covered):
            return CatalogueResolution("CONFLICT", "candidate_tvdb_episode_id_mismatch", "sha")
        if problem == "tail_ambiguous" and ep > covered:
            return CatalogueResolution("AMBIGUOUS", "unknown_catalogue_part", "sha")
        if ep > covered or (problem == "hole" and ep == 3):
            return CatalogueResolution("NOT_FOUND", "no_candidate_placement", "sha")
        number = ep + 1 if problem == "prefix_offset" else ep
        return CatalogueResolution("CANDIDATE", "requires_episode_corroboration", "sha",
                                   catalogue=CatalogueEpisode(456, number, (123,)))

    animap.catalogue_candidate.side_effect = candidate
    runtime = AnimeRuntime(bridge, animap, None, None, client_factory=factory)
    ctx = runtime.resolve(video)
    assert runtime.verify(ctx) is expected
    if expected:
        assert ctx.season_agreement
        assert runtime.revalidate(owner_key(video), ctx.hint, ctx.official) == ctx
        rows[1]["tvdbId"] = rows[0]["tvdbId"]
        assert runtime.revalidate(owner_key(video), ctx.hint, ctx.official) is None
    if series_type == "standard" and not expected:
        assert ctx is None


@pytest.mark.parametrize("url,root,backend", [
    ("https://api.jikan.moe", "https://api.tenrai.org/v1", "tenrai"),
    ("https://api.jikan.moe/v4/", "https://api.tenrai.org/v1", "tenrai"),
    ("https://api.tenrai.org", "https://api.tenrai.org/v1", "tenrai"),
    ("https://api.tenrai.org/v1", "https://api.tenrai.org/v1", "tenrai"),
    ("http://host.docker.internal:8080/v4", "http://host.docker.internal:8080/v4", "jikan"),
    ("http://127.0.0.1:8080", "http://127.0.0.1:8080/v4", "jikan"),
])
def test_mal_api_roots(tmp_path, url, root, backend):
    session = Mock()
    session.get.return_value = season_response()
    c = JikanEpisodeClient(url, tmp_path, session=session)
    c.get_season(123)
    assert c.backend == backend
    assert session.get.call_args.args[0] == root + "/anime/123/full"


@pytest.mark.parametrize("url", ["http://api.tenrai.org", "https://api.tenrai.org/v4",
                                 "https://api.jikan.moe/v1", "https://api.tenrai.org:8080"])
def test_invalid_public_roots(tmp_path, url):
    with pytest.raises(ValueError):
        JikanEpisodeClient(url, tmp_path)


def test_configured_mal_modes(tmp_path):
    local = "http://host.docker.internal:8080"
    assert configured_mal_client(None, tmp_path) is None
    assert configured_mal_client(local, tmp_path).backend == "jikan"
    assert configured_mal_client("https://api.jikan.moe", tmp_path).backend == "tenrai"
    assert configured_mal_client(local, tmp_path, "TENRAI_ONLY").backend == "tenrai"
    assert configured_mal_client(local, tmp_path, "LOCAL_JIKAN_ONLY").backend == "jikan"
    auto = configured_mal_client(local, tmp_path, "AUTO")
    assert (auto.primary.backend, auto.backup.backend) == ("tenrai", "jikan")
    assert auto.primary.cache_dir != auto.backup.cache_dir
    first = configured_mal_client(local, tmp_path, "LOCAL_FIRST")
    assert (first.primary.backend, first.backup.backend) == ("jikan", "tenrai")
    for mode, endpoint in [("AUTO", None), ("LOCAL_FIRST", "https://api.jikan.moe"),
                           ("LOCAL_JIKAN_ONLY", None), ("UNKNOWN", local), ("", local)]:
        with pytest.raises(ValueError):
            configured_mal_client(endpoint, tmp_path, mode)


def dual_client(tmp_path, primary_responses, backup_responses, *, monotonic=lambda: 0):
    first_session = Mock()
    first_session.get.side_effect = primary_responses
    second_session = Mock()
    second_session.get.side_effect = backup_responses
    kw = dict(clock=lambda: 1000000, monotonic=monotonic, sleep=lambda _: None)
    first = JikanEpisodeClient("https://api.tenrai.org/v1", tmp_path, session=first_session, **kw)
    second = JikanEpisodeClient("http://127.0.0.1:8080", tmp_path, session=second_session, **kw)
    return MalFallbackClient(first, second, monotonic=monotonic), first_session, second_session


@pytest.mark.parametrize("failure", [response(status=404), response(status=408),
                                    response(status=429), response(status=503), requests.Timeout()])
def test_mal_fallback_on_unavailable(tmp_path, failure):
    c, first, second = dual_client(tmp_path, [failure], [season_response()])
    assert c.get_season(123).mal_id == 123
    assert first.get.call_count == second.get.call_count == 1


@pytest.mark.parametrize("failure", [response(status=401), response(status=403), response(status=302),
                                    season_response(mid=456), response({"data": None})])
def test_invalid_mal_evidence_never_falls_back(tmp_path, failure):
    c, _, second = dual_client(tmp_path, [failure], [])
    with pytest.raises(JikanError):
        c.get_season(123)
    second.get.assert_not_called()


def test_mal_fallback_restarts_entire_episode_list(tmp_path):
    c, first, second = dual_client(tmp_path,
        [response(page([ep(1, "primary")], 2, True)), response(status=503)],
        [response(page([ep(1, "backup")], 2, True)), response(page([ep(2, "backup 2")], 2))])
    result = c.get(123)
    assert result.evidence.episodes[0].titles == ("backup",)
    assert result.evidence.episodes[1].titles == ("backup 2",)
    assert [call.kwargs["params"]["page"] for call in first.get.call_args_list] == [1, 2]
    assert [call.kwargs["params"]["page"] for call in second.get.call_args_list] == [1, 2]
    assert not c.primary._path(123).exists()
    assert c.backup._path(123).exists()


def test_mal_empty_or_invalid_pagination_does_not_fall_back(tmp_path):
    c, _, second = dual_client(tmp_path, [response(page([]))], [])
    assert c.get(123).evidence.episodes == ()
    second.get.assert_not_called()
    c, _, second = dual_client(tmp_path, [response(page([ep(1)], 2, False))], [])
    with pytest.raises(JikanError):
        c.get(456)
    second.get.assert_not_called()


def test_mal_retry_after_applies_across_ids(tmp_path):
    now = [0]
    c, first, second = dual_client(tmp_path,
        [response(status=429, headers={"Retry-After": "30"}), season_response(789)],
        [season_response(123), season_response(456)], monotonic=lambda: now[0])
    assert c.get_season(123).mal_id == 123
    now[0] = 29
    assert c.get_season(456).mal_id == 456
    assert first.get.call_count == 1
    assert second.get.call_count == 2
    now[0] = 30
    assert c.get_season(789).mal_id == 789
    assert first.get.call_count == 2


def test_mal_fallback_shared_deadline():
    first = Mock(backend="tenrai")
    second = Mock(backend="jikan")
    now = [0]

    def unavailable(*args, **kwargs):
        now[0] = 10
        raise JikanUnavailable("timeout")

    first.get_season.side_effect = unavailable
    c = MalFallbackClient(first, second, monotonic=lambda: now[0])
    c.get_season(123)
    first.get_season.assert_called_once_with(123, deadline=8)
    second.get_season.assert_called_once_with(123, deadline=15)
    now[0] = 0
    second.reset_mock()

    def exhausted(*args, **kwargs):
        now[0] = 16
        raise JikanUnavailable("timeout")

    first.get_season.side_effect = exhausted
    with pytest.raises(JikanUnavailable):
        c.get_season(123)
    second.get_season.assert_not_called()


def test_mal_runtime_explicit_mode_forwarded(monkeypatch):
    from anime.runtime import configured_runtime

    monkeypatch.setenv("SUBARRX_ANIME_RESOLVER_ENABLED", "1")
    monkeypatch.setenv("SUBARRX_ANIME_RESOLVER_DIR", "/snapshots")
    monkeypatch.setenv("SUBARRX_ANIBRIDGE_SHA256", "bridge")
    monkeypatch.setenv("SUBARRX_ANIMAP_SHA256", "animap")
    monkeypatch.setenv("SUBARRX_ANIME_JIKAN_URL", "http://host.docker.internal:8080/v4")
    monkeypatch.setenv("SUBARRX_ANIME_MAL_MODE", "AUTO")
    monkeypatch.delenv("SUBARRX_ANIME_ANILIST_ENABLED", raising=False)
    loader = Mock()
    monkeypatch.setattr("anime.runtime._load_runtime", loader)
    assert configured_runtime() is loader.return_value
    loader.assert_called_once_with("/snapshots", "bridge", "animap",
                                   "http://host.docker.internal:8080/v4", False, "AUTO")


@pytest.mark.parametrize("numbers", [[2, 1], [1, 1]])
def test_invalid_partial_episode_order_never_falls_back(tmp_path, numbers):
    c, first, second = dual_client(tmp_path,
        [response(page([ep(n) for n in numbers], 2, True)), response(status=503)],
        [response(page([ep(1)]))])
    with pytest.raises(JikanError):
        c.get(123)
    assert first.get.call_count == 1
    second.get.assert_not_called()
    assert not c.primary._path(123).exists()
