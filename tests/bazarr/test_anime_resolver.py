"""Shared resolver tests: no provider, network or production data required."""
from dataclasses import replace
from datetime import date
import hashlib
import json

import pytest

from anime.corroboration import OfficialEpisode, MalEpisode, MalEpisodeList, corroborate
from anime.resolver import AnimeEpisodeIndex, MAX_NUMBER


def run(start=1, end=3, *, kind="regular", targets=None, **extra):
    if targets is None:
        targets = [{"season": 2, "episode": 13, "episode_ids": [101, 102, 103]}]
    return {"kind": kind, "start": start, "end": end, "tvdb": targets, **extra}


def anime(*runs, aid=700, parent=42):
    return {"anidb_id": aid, "tvdb_id": parent, "episodes": list(runs)}


def snapshot(*rows, **extra):
    return {"version": 2, "generated_at": "2026-11-16T12:00:00Z",
            "sources": {"mapping": {}, "anidb": {}}, "attribution": {},
            "anime": list(rows), "entries": [], **extra}


def load(*rows, **extra):
    raw = json.dumps(snapshot(*rows, **extra)).encode()
    return AnimeEpisodeIndex.from_bytes(raw, hashlib.sha256(raw).hexdigest())


def test_offset_and_exact_ids():
    index = load(anime(run(anidb_episode_ids=[11, 12, 13])))
    out = index.resolve(42, 2, 14, tvdb_episode_id=102)
    assert out.status == "MAPPED"
    assert out.mapping.anidb_id == 700
    assert out.mapping.anidb_episode == 2
    assert out.mapping.anidb_episode_id == 12
    assert out.mapping.tvdb_episode_id == 102
    assert out.dataset_sha256 == index.dataset_sha256
    assert index.resolve(42, 2, 13).mapping.anidb_episode == 1
    assert index.resolve(42, 2, 15).mapping.anidb_episode == 3


@pytest.mark.parametrize("series,season,episode", [(42, 2, 12), (42, 2, 16), (42, 1, 14), (43, 2, 14)])
def test_no_guessed_fallback(series, season, episode):
    result = load(anime(run())).resolve(series, season, episode)
    assert result.status == "NOT_FOUND"
    assert result.mapping is None


def test_conflicting_episode_id():
    assert load(anime(run())).resolve(42, 2, 14, tvdb_episode_id=999).status == "CONFLICT"


def test_missing_episode_id_not_invented():
    index = load(anime(run(targets=[{"season": 2, "episode": 13}])))
    assert index.resolve(42, 2, 14).mapping.tvdb_episode_id is None
    assert index.resolve(42, 2, 14, tvdb_episode_id=102).status == "UNSUPPORTED"


def test_competing_anime_placements():
    index = load(anime(run()), anime(run(), aid=701))
    assert index.resolve(42, 2, 14).status == "AMBIGUOUS"


def test_default_does_not_state_episode_even_outside_its_range():
    default = anime(run(targets=[{"season": 2, "episode": 1, "default": True}]), aid=701)
    index = load(anime(run()), default)
    assert index.resolve(42, 2, 14).reason == "default_season_placement"
    assert index.resolve(42, 2, 100).mapping is None
    assert index.resolve(42, 3, 14).status == "NOT_FOUND"


def test_multi_target_episode_never_resolved_as_single():
    index = load(anime(run(targets=[{"season": 2, "episode": 13},
                                    {"series": 99, "season": 1, "episode": 1}])))
    assert index.resolve(42, 2, 14).status == "AMBIGUOUS"
    assert index.resolve(99, 1, 2).status == "AMBIGUOUS"


def test_explicit_cross_series_single_target():
    index = load(anime(run(targets=[{"series": 99, "season": 1, "episode": 1}])))
    assert index.resolve(99, 1, 2).mapping.anidb_episode == 2
    assert index.resolve(42, 1, 2).status == "NOT_FOUND"


def test_nonregular_and_specials():
    index = load(anime(run(kind="special")))
    assert index.resolve(42, 2, 14).status == "UNSUPPORTED"
    assert index.resolve(42, 0, 1).status == "UNSUPPORTED"


def test_nonregular_competing_with_regular():
    index = load(anime(run(), run(kind="special")))
    assert index.resolve(42, 2, 14).status == "AMBIGUOUS"


def test_large_run_without_expanding_all_episodes():
    index = load(anime(run(end=MAX_NUMBER, targets=[{"season": 1, "episode": 1}])))
    assert len(index._placements[(42, 1)]) == 1
    assert index.resolve(42, 1, MAX_NUMBER).mapping.anidb_episode == MAX_NUMBER


@pytest.mark.parametrize("row", [
    anime(run(end=4)),
    anime(run(start=True)),
    anime(run(targets=[{"season": True, "episode": 13}])),
    anime(run(targets=[{"season": 2, "episode": MAX_NUMBER}])),
    anime(run(targets=[{"season": 2, "episode": 13, "default": False}])),
    anime(run(targets=[{"season": 2, "episode": 13, "episode_ids": [1, True, 3]}])),
    anime(run(kind="unknown")),
    anime(run(), run()),
])
def test_malformed_relevant_rows_rejected(row):
    with pytest.raises(ValueError):
        load(row)


def test_duplicate_anime_rows_rejected():
    with pytest.raises(ValueError, match="Duplicate AniDB"):
        load(anime(run()), anime(run()))


@pytest.mark.parametrize("raw", [
    b'{"version":2,"version":2}',
    b'{"version":2,"Version":2}',
    b'{"version":NaN}',
    b'{"version":1}',
])
def test_invalid_dataset(raw):
    with pytest.raises(ValueError):
        AnimeEpisodeIndex.from_bytes(raw, hashlib.sha256(raw).hexdigest())


def test_mismatched_hash_and_old_schema():
    raw = json.dumps(snapshot()).encode()
    with pytest.raises(ValueError, match="SHA256 mismatch"):
        AnimeEpisodeIndex.from_bytes(raw, "0" * 64)
    with pytest.raises(ValueError, match="Unsupported"):
        load(sources={"anime_lists": {}})


@pytest.mark.parametrize("target", [(True, 2, 14), (42, -1, 1), (42, 2, 0), (42, 2, MAX_NUMBER + 1)])
def test_invalid_request(target):
    with pytest.raises(ValueError):
        load(anime(run())).resolve(*target)


def test_snapshot_is_immutable_and_lookup_reusable():
    index = load(anime(run()))
    before = index.resolve(42, 2, 14)
    with pytest.raises(TypeError):
        index._placements[(42, 2)] = ()
    assert index.resolve(42, 2, 14) == before
    replacement = load(anime(run(), aid=701))
    assert replacement.resolve(42, 2, 14).mapping.anidb_id == 701
    assert index.resolve(42, 2, 14) == before

# Catalogue parts use AniList entry order, not the TVDB or AniDB number.
def catalogue_anime(*runs, aid=700, parent=42, last=3):
    return {**anime(*runs, aid=aid, parent=parent), "last": {"regular": last}}


def entry(*parts, alid=123, aids=(700,), mal=(456,)):
    return {"anilist_id": alid, "ids": {"anidb": list(aids), "mal": list(mal)},
            "parts": list(parts)}


def part(aid=700, **fields):
    return {"anidb_id": aid, "kind": "regular", **fields}


def test_catalogue_whole_entry():
    idx = load(catalogue_anime(run()), entries=[entry(part())])
    result = idx.resolve_catalogue(42, 2, 14)
    assert result.status == "MAPPED"
    assert result.mapping.anidb_episode == 2
    assert result.catalogue.anilist_id == 123
    assert result.catalogue.anilist_episode == 2
    assert result.catalogue.mal_ids == (456,)


def test_split_entry_renumbering():
    row = catalogue_anime(run(start=13, end=15), last=15)
    idx = load(row, entries=[entry(part(start=1, end=12), alid=111),
                             entry(part(start=13, end=15), alid=222, mal=(888,))])
    result = idx.resolve_catalogue(42, 2, 14)
    assert result.catalogue.anilist_id == 222
    assert result.catalogue.anilist_episode == 2
    assert result.catalogue.mal_ids == (888,)


def test_multiple_ordered_parts():
    first = catalogue_anime(run(), aid=700)
    second = catalogue_anime(run(targets=[{"season": 2, "episode": 16}]), aid=701)
    idx = load(first, second, entries=[entry(part(), part(701), aids=(700, 701))])
    assert idx.resolve_catalogue(42, 2, 17).catalogue.anilist_episode == 5


def test_part_order_not_anidb_id_order():
    first = catalogue_anime(run(), aid=700)
    second = catalogue_anime(run(targets=[{"season": 2, "episode": 16}]), aid=701)
    idx = load(first, second, entries=[entry(part(701), part(), aids=(700, 701))])
    assert idx.resolve_catalogue(42, 2, 14).catalogue.anilist_episode == 5


def test_disjoint_ranges_inside_entry():
    row = catalogue_anime(run(start=4, end=6), last=6)
    idx = load(row, entries=[entry(part(start=1, end=2), part(start=4, end=6))])
    assert idx.resolve_catalogue(42, 2, 14).catalogue.anilist_episode == 4


def test_catalogue_overlap_is_ambiguous():
    idx = load(catalogue_anime(run()), entries=[entry(part()), entry(part(), alid=124)])
    assert idx.resolve_catalogue(42, 2, 14).status == "AMBIGUOUS"


def test_repeated_part_is_ambiguous():
    idx = load(catalogue_anime(run()), entries=[entry(part(), part())])
    assert idx.resolve_catalogue(42, 2, 14).status == "AMBIGUOUS"


def test_unknown_entry_competes():
    idx = load(catalogue_anime(run()), entries=[entry(part()), entry(alid=124)])
    assert idx.resolve_catalogue(42, 2, 14).reason == "unknown_catalogue_part"


def test_combined_part_not_single_episode():
    idx = load(catalogue_anime(run()), entries=[entry(part(combined=True))])
    assert idx.resolve_catalogue(42, 2, 14).status == "UNSUPPORTED"


def test_unknown_length_prevents_later_offset():
    first = anime(aid=701)
    second = catalogue_anime(run())
    idx = load(first, second, entries=[entry(part(701), part(), aids=(700, 701))])
    assert idx.resolve_catalogue(42, 2, 14).status == "UNSUPPORTED"


def test_catalogue_preserves_missing_mal_id():
    idx = load(catalogue_anime(run()), entries=[entry(part(), mal=())])
    assert idx.resolve_catalogue(42, 2, 14).catalogue.mal_ids == ()


def test_catalogue_does_not_invent_unique_mal_id():
    idx = load(catalogue_anime(run()), entries=[entry(part(), mal=(456, 457))])
    assert idx.resolve_catalogue(42, 2, 14).catalogue.mal_ids == (456, 457)


def test_no_catalogue_entry():
    idx = load(catalogue_anime(run()))
    result = idx.resolve_catalogue(42, 2, 14)
    assert result.status == "NOT_FOUND"
    assert result.mapping is not None
    assert result.catalogue is None


def test_default_placement_cannot_be_promoted():
    idx = load(catalogue_anime(run(targets=[{"season": 2, "episode": 13, "default": True}])),
               entries=[entry(part())])
    result = idx.resolve_catalogue(42, 2, 14)
    assert result.status == "AMBIGUOUS"
    assert result.mapping is None
    assert result.catalogue is None


@pytest.mark.parametrize("entries", [
    [entry(part(start=1))],
    [entry(part(start=1, end=4))],
    [entry(part(701))],
    [entry(part(), aids=(701,))],
    [entry(part(combined=True, start=1, end=2))],
    [entry(part(combined=False))],
    [entry(part()), entry(part())],
    [entry(part(), mal=(456, 456))],
])
def test_invalid_catalogue_shape(entries):
    with pytest.raises(ValueError):
        load(catalogue_anime(run()), entries=entries)

def default_catalogue_index(*, targets=None, extra=()):
    if targets is None:
        targets = [{"season": 2, "episode": 13, "episode_ids": [101, 102, 103], "default": True}]
    return load(catalogue_anime(run(targets=targets)), *extra, entries=[entry(part())])


def test_candidate_does_not_change_strict_resolution():
    idx = default_catalogue_index()
    result = idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=102)
    assert result.status == "CANDIDATE"
    assert result.catalogue.anilist_episode == 2
    assert idx.resolve_catalogue(42, 2, 14, tvdb_episode_id=102).status == "AMBIGUOUS"


def test_candidate_requires_exact_tvdb_episode_id():
    idx = default_catalogue_index()
    assert idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=999).status == "CONFLICT"
    assert idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=103).status == "CONFLICT"
    with pytest.raises(ValueError):
        idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=True)


def test_missing_default_ids_block_candidate():
    idx = default_catalogue_index(targets=[{"season": 2, "episode": 13, "default": True}])
    assert idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=102).reason == "default_episode_ids_missing"


def test_competing_default_placement_blocks_candidate():
    other = catalogue_anime(run(targets=[{"season": 2, "episode": 13,
                                          "episode_ids": [201, 202, 203], "default": True}]), aid=701)
    idx = default_catalogue_index(extra=(other,))
    assert idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=102).status == "AMBIGUOUS"


def test_stated_placement_inside_default_season_is_candidate():
    row = catalogue_anime(run(start=1, end=2, targets=[{"season": 2, "episode": 13,
                                                        "episode_ids": [101, 102]}]),
                          run(start=3, end=3, targets=[{"season": 2, "episode": 15,
                                                        "episode_ids": [103], "default": True}]))
    idx = load(row, entries=[entry(part())])
    assert idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=102).status == "CANDIDATE"


def test_candidate_multi_target_rejected():
    idx = default_catalogue_index(targets=[{"season": 2, "episode": 13,
                                             "episode_ids": [101, 102, 103], "default": True},
                                            {"series": 99, "season": 1, "episode": 1}])
    assert idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=102).status == "AMBIGUOUS"




def evidence_fixture():
    official = OfficialEpisode(42, 2, 14, 102, "Last Test: Shaman Fight", date(2022, 4, 14))
    rows = (MalEpisode(1, ("First Fight",), date(2022, 4, 7)),
            MalEpisode(2, ("Last Test Shaman Fight",), date(2022, 4, 14)),
            MalEpisode(3, ("Final Fight",), date(2022, 4, 21)))
    return official, MalEpisodeList(456, rows, True)


def test_exact_title_and_date_corroborate_without_admission():
    official, evidence = evidence_fixture()
    idx = default_catalogue_index()
    result = corroborate(idx, official, evidence)
    assert result.status == "CORROBORATED"
    assert result.catalogue.anilist_episode == 2
    assert idx.resolve_catalogue(42, 2, 14, tvdb_episode_id=102).status == "AMBIGUOUS"


@pytest.mark.parametrize("changes", [
    {"complete": False}, {"mal_id": 999}, {"episodes": ()},
])
def test_bad_evidence_does_not_corroborate(changes):
    official, evidence = evidence_fixture()
    assert corroborate(default_catalogue_index(), official, replace(evidence, **changes)).status != "CORROBORATED"


@pytest.mark.parametrize("changes", [
    {"title": "Different title"}, {"title": "Episode 2"}, {"air_date": date(2022, 4, 15)},
    {"air_date": None}, {"episode_id": 999},
])
def test_official_mismatch_does_not_corroborate(changes):
    official, evidence = evidence_fixture()
    assert corroborate(default_catalogue_index(), replace(official, **changes), evidence).status != "CORROBORATED"


def test_duplicate_title_and_date_blocked():
    official, evidence = evidence_fixture()
    duplicate = replace(evidence.episodes[1], number=4)
    result = corroborate(default_catalogue_index(), official,
                         replace(evidence, episodes=(*evidence.episodes, duplicate)))
    assert result.status == "AMBIGUOUS"


def test_wrong_mal_number_blocked():
    official, evidence = evidence_fixture()
    wrong = replace(evidence.episodes[1], number=4)
    result = corroborate(default_catalogue_index(), official,
                         replace(evidence, episodes=(evidence.episodes[0], wrong, evidence.episodes[2])))
    assert result.status == "NOT_FOUND"


def test_duplicate_episode_number_blocked():
    official, evidence = evidence_fixture()
    result = corroborate(default_catalogue_index(), official,
                         replace(evidence, episodes=(*evidence.episodes, evidence.episodes[1])))
    assert result.status == "CONFLICT"


def test_unknown_competing_date_blocks_uniqueness():
    official, evidence = evidence_fixture()
    unknown = replace(evidence.episodes[1], number=4, air_date=None)
    result = corroborate(default_catalogue_index(), official,
                         replace(evidence, episodes=(*evidence.episodes, unknown)))
    assert result.status == "UNSUPPORTED"



def coordination_bridge(al_number=2, mal_number=1, mal_id=456, al_id=123):
    import json
    import hashlib
    from anime.anibridge import AniBridgeEpisodeIndex
    raw = json.dumps({"tvdb_show:42:s2": {
        f"anilist:{al_id}": {"14": str(al_number)},
        f"mal:{mal_id}": {"14": str(mal_number)},
    }}).encode()
    return AniBridgeEpisodeIndex.from_bytes(raw, hashlib.sha256(raw).hexdigest())


def test_coordinate_separate_mal_number():
    from anime.coordination import coordinate
    official, evidence = evidence_fixture()
    # MAL episode 1, not AniList episode 2, carries the exact evidence.
    evidence = replace(evidence, episodes=(
        replace(evidence.episodes[1], number=1),
        replace(evidence.episodes[0], number=2), evidence.episodes[2]))
    idx = default_catalogue_index()
    al_id = idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=102).catalogue.anilist_id
    out = coordinate(idx, coordination_bridge(al_id=al_id), official, evidence)
    assert out.status == "SEPARATE_NUMBERING"
    assert out.mal_status == "CORROBORATED"
    assert out.bridge.anilist.episode.episode == 2
    assert out.bridge.mal.episode.episode == 1
    assert idx.resolve_catalogue(42, 2, 14, tvdb_episode_id=102).status == "AMBIGUOUS"


@pytest.mark.parametrize("changes, expected", [
    ({"mal_number": 2}, "CONSISTENT_EVIDENCE"),
    ({"mal_number": 1}, "UNRESOLVED"),
    ({"mal_id": 999}, "CONFLICT"),
    ({"al_number": 3}, "CONFLICT"),
])
def test_coordinate_competing_catalogue_claims(changes, expected):
    from anime.coordination import coordinate
    official, evidence = evidence_fixture()
    idx = default_catalogue_index()
    al_id = idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=102).catalogue.anilist_id
    out = coordinate(idx, coordination_bridge(al_id=al_id, **changes), official, evidence)
    assert out.status == expected


def test_coordinate_missing_evidence_and_official_conflict():
    from anime.coordination import coordinate
    official, evidence = evidence_fixture()
    idx = default_catalogue_index()
    al_id = idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=102).catalogue.anilist_id
    bridge = coordination_bridge(al_id=al_id, mal_number=2)
    assert coordinate(idx, bridge, official).status == "UNVERIFIED"
    assert coordinate(idx, bridge, replace(official, episode_id=999), evidence).status == "UNRESOLVED"
    assert coordinate(idx, bridge, official, replace(evidence, complete=False)).status == "UNRESOLVED"



def test_coordinate_keeps_mal_evidence_without_resolving_anilist_conflict():
    from anime.coordination import coordinate
    official, evidence = evidence_fixture()
    idx = default_catalogue_index()
    al_id = idx.catalogue_candidate(42, 2, 14, tvdb_episode_id=102).catalogue.anilist_id
    bridge = coordination_bridge(al_id=al_id, al_number=3, mal_number=2)
    out = coordinate(idx, bridge, official, evidence)
    assert out.status == "CONFLICT"
    assert out.reason == "anilist_crosswalk_disagreement"
    assert out.mal_status == "CORROBORATED"
    assert coordinate(idx, bridge, official).mal_status == "NOT_CHECKED"
    assert coordinate(idx, bridge, official, replace(evidence, complete=False)).mal_status == "UNSUPPORTED"
    wrong_mal = coordination_bridge(al_id=al_id, al_number=3, mal_number=2, mal_id=999)
    assert coordinate(idx, wrong_mal, official, evidence).mal_status == "NOT_CHECKED"



def test_tvdb_first_season_identity_discovery():
    from anime.season import discover_season_ids
    idx = default_catalogue_index()
    bridge = coordination_bridge()
    assert idx.season_ids(42, 2, "mal") == (456,)
    assert idx.season_ids(42, 0, "mal") == ()
    assert idx.season_ids(42, 3, "mal") == ()
    assert discover_season_ids(42, 2, bridge, idx).source == "anibridge"
    fallback = discover_season_ids(42, 2, None, idx)
    assert fallback.source == "animap"
    assert fallback.mal_ids == (456,)
    assert discover_season_ids(42, 3, bridge, idx).source == "none"
    assert idx.resolve_catalogue(42, 2, 14).status == "AMBIGUOUS"
