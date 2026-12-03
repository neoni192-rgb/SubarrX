"""AniBridge v3 crosswalk tests using synthetic ranges."""
import hashlib
import json

import pytest

from anime.anibridge import AniBridgeEpisodeIndex, BridgeEpisode
from anime.resolver import MAX_NUMBER


def load(data):
    raw = json.dumps(data).encode()
    return AniBridgeEpisodeIndex.from_bytes(raw, hashlib.sha256(raw).hexdigest())


def pair(al=None, mal=None):
    return {"tvdb_show:42:s2": {
        "anilist:123": {"1-12": "2-13"} if al is None else al,
        "mal:456": {"1-12": "1-12"} if mal is None else mal,
    }}


def test_separate_catalogue_numbers():
    index = load(pair())
    out = index.resolve(42, 2, 1)
    assert out.status == "CANDIDATE"
    assert out.anilist.episode == BridgeEpisode(123, 2)
    assert out.mal.episode == BridgeEpisode(456, 1)
    assert index.resolve(42, 2, 12).anilist.episode == BridgeEpisode(123, 13)
    assert out.dataset_sha256 == index.dataset_sha256


def test_split_season():
    data = pair()
    data["tvdb_show:42:s2"].update({
        "anilist:124": {"13-24": "1-12"},
        "mal:457": {"13-24": "1-12"},
    })
    out = load(data).resolve(42, 2, 13)
    assert out.anilist.episode == BridgeEpisode(124, 1)
    assert out.mal.episode == BridgeEpisode(457, 1)


def test_singleton_is_not_open_range():
    index = load(pair({"3": "8"}, {"3": "4"}))
    assert index.resolve(42, 2, 3).anilist.episode == BridgeEpisode(123, 8)
    assert index.resolve(42, 2, 4).status == "NOT_FOUND"


def test_no_reverse_or_absolute_inference():
    index = load({"anilist:123": {"tvdb_show:42:s2": {"1-12": "1-12"}}})
    assert index.resolve(42, 2, 1).status == "NOT_FOUND"
    assert load(pair()).resolve(42, 1, 1).status == "NOT_FOUND"
    assert load(pair()).resolve(42, 2, 13).status == "NOT_FOUND"


def test_identity_link_only_is_not_episode_mapping():
    assert load(pair({}, {})).resolve(42, 2, 1).status == "NOT_FOUND"


@pytest.mark.parametrize("target", ["1-", "1-6,8-13", "1-24|2", "1-6|-2",
                                    "1-11", "1-12|0", None])
def test_complex_target_blocks_overlap(target):
    data = pair({"1-12": target, "1-11": "1-11"})
    out = load(data).resolve(42, 2, 4)
    assert out.status == "UNSUPPORTED"
    assert out.anilist.episode is None


def test_open_source_range_blocks_only_affected_episodes():
    index = load(pair({"1-5": "1-5", "6-": "6-"}))
    assert index.resolve(42, 2, 5).status == "CANDIDATE"
    assert index.resolve(42, 2, 6).status == "UNSUPPORTED"


def test_competing_ids_and_overlapping_rules_are_ambiguous():
    data = pair()
    data["tvdb_show:42:s2"]["anilist:124"] = {"1-12": "1-12"}
    assert load(data).resolve(42, 2, 1).status == "AMBIGUOUS"
    assert load(pair({"1-12": "2-13", "1-5": "2-6"})).resolve(42, 2, 2).status == "AMBIGUOUS"


def test_missing_pair_not_success():
    out = load(pair(mal={})).resolve(42, 2, 1)
    assert out.status == "NOT_FOUND"
    assert out.anilist.status == "CANDIDATE"
    assert out.mal.episode is None


def test_special_season_unsupported():
    assert load({"tvdb_show:42:s0": {"anilist:123": {"1": "1"},
                                     "mal:456": {"1": "1"}}}).resolve(42, 0, 1).status == "UNSUPPORTED"


@pytest.mark.parametrize("data", [
    {"$meta": {"schema_version": "4.0"}},
    {"$includes": ["other.json"]},
    {"tvdb_show:42": {}},
    {"tvdb_show:42:s2": {"anilist:0": {"1": "1"}}},
    pair({"0": "1"}),
    pair({"12-1": "1-12"}),
    pair({"1": str(MAX_NUMBER + 1)}),
    pair({"1": 1}),
    pair({"1": "bad"}),
])
def test_malformed_relevant_data_rejected(data):
    with pytest.raises(ValueError):
        load(data)


@pytest.mark.parametrize("raw", [
    b'{"tvdb_show:42:s2":{},"TVDB_SHOW:42:S2":{}}',
    b'{"tvdb_show:42:s2":{"anilist:123":{"1":"1","1":"2"}}}',
    b'{"x":NaN}',
    b'[]',
])
def test_malformed_json_rejected(raw):
    with pytest.raises(ValueError):
        AniBridgeEpisodeIndex.from_bytes(raw, hashlib.sha256(raw).hexdigest())


def test_digest_and_immutability():
    raw = json.dumps(pair()).encode()
    with pytest.raises(ValueError, match="SHA256 mismatch"):
        AniBridgeEpisodeIndex.from_bytes(raw, "0" * 64)
    index = load(pair())
    with pytest.raises(TypeError):
        index._rules[(42, 2, "mal")] = ()


@pytest.mark.parametrize("args", [(True, 2, 1), (42, -1, 1), (42, 2, 0), (42, 2, True)])
def test_bad_request(args):
    with pytest.raises(ValueError):
        load(pair()).resolve(*args)


def test_v3_metadata_accepted():
    assert load({"$meta": {"schema_version": "3.0.3"}, **pair()}).resolve(42, 2, 1).status == "CANDIDATE"



def test_season_identity_links_without_episode_mapping():
    index = load(pair({}, {}))
    assert index.season_ids(42, 2, "mal") == (456,)
    assert index.season_ids(42, 2, "anilist") == (123,)
    assert index.resolve(42, 2, 1).status == "NOT_FOUND"
    assert index.season_ids(42, 0, "mal") == ()
    assert index.season_ids(42, 3, "mal") == ()
    with pytest.raises(ValueError):
        index.season_ids(42, 2, "unknown")


def test_season_ids_preserve_all_parts():
    data = pair()
    data["tvdb_show:42:s2"]["mal:457"] = {}
    assert load(data).season_ids(42, 2, "mal") == (456, 457)
