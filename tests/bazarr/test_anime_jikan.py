"""Jikan client/cache regression tests; fake HTTP, real temporary files."""
from datetime import date
import json
from unittest.mock import Mock

import pytest
import requests

from anime.jikan import JikanEpisodeClient, JikanError, POSITIVE_TTL, EMPTY_TTL


def ep(number, title="Episode title", aired="2026-10-05T00:00:00+00:00"):
    return {"mal_id": number, "title": title, "title_japanese": None,
            "title_romanji": None, "aired": aired}


def page(rows, last=1, more=False):
    return {"pagination": {"last_visible_page": last, "has_next_page": more}, "data": rows}


def response(data=None, *, status=200, raw=None):
    r = Mock()
    r.status_code = status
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
        "mal_episode": 12}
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
