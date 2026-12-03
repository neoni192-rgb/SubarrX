from dataclasses import replace

import pytest

from anime.season import LocalSeason, MalSeason, resolve_season


local = LocalSeason(("Example Anime",), 2025, 12, True)
first = MalSeason(100, ("EXAMPLE anime!",), 2025, 12, "TV", (200,))
second = MalSeason(200, ("Example Anime Part 2",), 2026, 12, "TV")


def test_simple_match():
    out = resolve_season(local, (first, second))
    assert out.status == "CANDIDATE"
    assert out.episode(1) == (100, 1)
    assert out.episode(12) == (100, 12)
    assert out.episode(13) is None


def test_split_cour():
    out = resolve_season(replace(local, episode_count=24), (second, first))
    assert out.status == "CANDIDATE"
    assert out.episode(12) == (100, 12)
    assert out.episode(13) == (200, 1)
    assert out.episode(24) == (200, 12)


@pytest.mark.parametrize("changes", [
    {"year": 2024}, {"titles": ("Unrelated",)}, {"episode_count": 13},
    {"regular_contiguous": False},
])
def test_local_mismatch(changes):
    assert resolve_season(replace(local, **changes), (first, second)).status != "CANDIDATE"


@pytest.mark.parametrize("changes", [
    {"episodes": None}, {"episodes": True}, {"kind": "OVA"},
    {"year": None}, {"episodes": 13},
])
def test_catalogue_mismatch(changes):
    assert resolve_season(local, (replace(first, **changes),)).status != "CANDIDATE"


def test_competing_title_year_matches():
    assert resolve_season(local, (first, replace(first, mal_id=101))).status == "AMBIGUOUS"


def test_unknown_competing_count():
    assert resolve_season(local, (first, replace(first, mal_id=101, episodes=None))).status == "AMBIGUOUS"


@pytest.mark.parametrize("links", [(), (200, 300), (100,), (999,)])
def test_no_guessed_sequel_order(links):
    assert resolve_season(replace(local, episode_count=24),
                          (replace(first, sequels=links), second)).status != "CANDIDATE"


def test_duplicate_ids():
    assert resolve_season(local, (first, first)).status == "AMBIGUOUS"


def test_chronological_conflict():
    assert resolve_season(replace(local, episode_count=24),
                          (first, replace(second, year=2024))).status != "CANDIDATE"


def test_separate_remake():
    assert resolve_season(local, (first, replace(first, mal_id=101, year=1999))).episode(1) == (100, 1)
