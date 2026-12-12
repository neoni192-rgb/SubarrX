# coding=utf-8
"""Hub candidates must be scored on their release information, not just their ids.

The download scorer reuses a subtitle's match set when it is already populated
rather than recomputing it. A Provider Hub candidate arrives from the worker
with a lean set already in place: title, year, imdb id. So the recomputation
that adds source, resolution and release-group matches never ran on that path,
every hub candidate scored identically, and the first one listed won. A user
searching for a 2160p WEB release could be handed a Blu-ray subtitle for a
different release group.

The priority-ordered listing path calls get_matches itself, which is why this
only showed up with Provider Priority disabled and why manual search looked
right.
"""

import pytest
from subzero.language import Language

import app.database  # noqa: F401


VIDEO_RELEASE = "Show.S01E01.2160p.WEB-DL.DDP5.1.H.265-NTb"
OTHER_RELEASE = "Show.S01E01.1080p.BluRay.x264-GRP"


def _video():
    from subliminal_patch.core import Episode

    video = Episode(VIDEO_RELEASE + ".mkv", "Show", 1, 1)
    video.release_group = "NTb"
    video.resolution = "2160p"
    video.source = "Web"
    video.year = 2019
    return video


class _LeanSubtitle:
    """A candidate that arrives with a lean match set, like a hub worker sends."""

    provider_name = "hub-provider"
    hearing_impaired_verifiable = False
    hash_verifiable = False

    def __init__(self, release_info, matches_need_video):
        self.language = Language("eng")
        self.release_info = release_info
        self.matches = {"series", "year"}
        self.hearing_impaired = False
        self.matches_need_video = matches_need_video
        self.get_matches_calls = 0

    def get_matches(self, video):
        from subliminal_patch.providers.utils import update_matches

        self.get_matches_calls += 1
        matches = {"series", "year"}
        update_matches(matches, video, self.release_info)
        self.matches = set(matches)
        return matches


def _score(subtitle, video):
    from subliminal_patch.score import compute_score

    matches = (subtitle.get_matches(video)
               if getattr(subtitle, "matches_need_video", False) or not subtitle.matches
               else subtitle.matches)
    return compute_score(matches, subtitle, video, "don't prefer")[0]


def test_the_hub_subtitle_class_declares_that_it_needs_the_video():
    """The capability is declared on the candidate rather than inferred from its
    class name: a rename or a subclass would silently put the bug back."""
    from provider_hub.protocol import HubWorkerSubtitle

    assert getattr(HubWorkerSubtitle, "matches_need_video", False) is True


def test_the_download_scorer_recomputes_for_a_candidate_that_asks_for_it():
    from subliminal_patch.core import SZProviderPool

    video = _video()
    matching = _LeanSubtitle(VIDEO_RELEASE, matches_need_video=True)
    mismatching = _LeanSubtitle(OTHER_RELEASE, matches_need_video=True)

    scored = SZProviderPool._score_subtitles(
        [matching, mismatching], video, [Language("eng")], "don't prefer")

    assert [s for s, *_ in scored][0] is matching, (
        "the candidate matching the video's source, resolution and release group "
        "did not come first"
    )
    assert scored[0][1] > scored[1][1]


def test_a_candidate_that_does_not_ask_is_scored_on_what_it_arrived_with():
    """Every other provider computes its matches when it lists. Recomputing for
    them would change behaviour well outside this fix."""
    from subliminal_patch.core import SZProviderPool

    video = _video()
    ordinary = _LeanSubtitle(VIDEO_RELEASE, matches_need_video=False)

    SZProviderPool._score_subtitles([ordinary], video, [Language("eng")], "don't prefer")

    assert ordinary.get_matches_calls == 0


def test_recomputing_twice_gives_the_same_answer():
    """The priority-enabled path already calls get_matches while listing, so the
    download path calls it a second time. The set is derived from a frozen base
    each time, so the second call has to agree with the first."""
    video = _video()
    subtitle = _LeanSubtitle(VIDEO_RELEASE, matches_need_video=True)

    first = subtitle.get_matches(video)
    second = subtitle.get_matches(video)

    assert first == second


@pytest.mark.parametrize("release_info,expected", [
    (VIDEO_RELEASE, True),
    (OTHER_RELEASE, False),
])
def test_release_information_is_what_separates_the_candidates(release_info, expected):
    video = _video()
    subtitle = _LeanSubtitle(release_info, matches_need_video=True)

    matches = subtitle.get_matches(video)

    assert ("release_group" in matches) is expected


def test_a_worker_cannot_switch_the_capability_off_through_display():
    """The display dictionary is cosmetic worker-supplied data. A plugin that
    happened to send matches_need_video=False would put the scoring bug back for
    itself, silently, and the host would have no idea."""
    from provider_hub import protocol

    assert "matches_need_video" in protocol._RESERVED_DISPLAY_ATTRS


def test_display_metadata_cannot_replace_the_release_information_scoring_reads():
    """`display` is cosmetic. `release_info` is not: with matches_need_video on,
    get_matches recomputes source, resolution and release group from it every
    time a priority-disabled listing is scored.

    Applying the display dictionary last meant a plugin sending a tidier label
    under the same key overwrote the scoring input, discarding the very matches
    that separate one candidate from another."""
    from provider_hub.protocol import candidate_from_worker

    subtitle = candidate_from_worker("hub-provider", {
        "id": "abc",
        "language": {"alpha3": "eng"},
        "provider_payload": {"provider": "hub-provider"},
        "release_info": VIDEO_RELEASE,
        "display": {"release_info": "Season 1 (English)", "release": "pretty label"},
    })

    assert subtitle.release_info == VIDEO_RELEASE, (
        'a cosmetic display value replaced the release information the scorer '
        f'reads; got {subtitle.release_info!r}')
    assert getattr(subtitle, "release", None) == "pretty label", (
        'genuinely cosmetic display keys must still come through')



@pytest.mark.parametrize("release_info,video_group,expected", [
    ("SubsPlease", "subsplease", True),
    ("Erai-raws", "Erai-raws", True),
    ("Judas", "Judas", True),
    ("Judas", "SubsPlease", False),
    ("Erai-raws", "Erai", False),
    ("SubsPlease", None, False),
    ("Show.S01E01.2160p.WEB-DL.DDP5.1.H.265-NTb", "NTb", False),
    ("SubsPlease\nJudas", "SubsPlease", False),
    ("", "SubsPlease", False),
])
def test_ansi2_group_declaration_only_scores_exact_group(release_info, video_group, expected):
    from provider_hub.protocol import candidate_from_worker
    from subliminal_patch.score import ComputeScore

    video = _video()
    video.original_series = True
    video.release_group = video_group
    video.streaming_service = None
    base = {"series", "season", "episode"}
    subtitle = candidate_from_worker("ansi2", {
        "provider": "ansi2", "id": "test",
        "language": {"alpha3": "pol"},
        "provider_payload": {"provider": "ansi2"},
        "matches": sorted(base), "release_info": release_info,
        "display": {"declared_sync_group": video_group, "release": VIDEO_RELEASE},
    })
    matches = subtitle.get_matches(video)
    assert matches == base | ({"release_group"} if expected else set())
    assert subtitle.matches == matches
    scorer = ComputeScore()
    scorer.modifier = None
    scorer.ai_translated_penalty = None
    assert scorer(matches, subtitle, video)[0] == (240 if expected else 220)
    assert subtitle.get_matches(video) == base | ({"release_group"} if expected else set())


def test_ansi2_group_only_does_not_change_other_hub_providers():
    from provider_hub.protocol import candidate_from_worker

    video = _video()
    subtitle = candidate_from_worker("anotherhub", {
        "provider": "ansi2", "id": "test", "language": {"alpha3": "eng"},
        "provider_payload": {"provider": "ansi2"},
        "matches": ["series", "season", "episode"], "release_info": VIDEO_RELEASE,
    })
    assert {"source", "resolution", "release_group"} <= subtitle.get_matches(video)

@pytest.mark.parametrize("name,expected", [
    ("[Judas] Example Anime - 05v2 [1080p][HEVC x265 10bit][AAC].mkv",
     {"release_group": "Judas", "video_release_version": 2, "video_codec": "H.265",
      "color_depth": "10-bit", "resolution": "1080p", "audio_codec": "AAC"}),
    ("[Anime Time] Example Anime - 05v3 [BD 1080p AV1 10bit FLAC].mkv",
     {"release_group": "Anime Time", "video_release_version": 3, "video_codec": "AV1",
      "color_depth": "10-bit", "resolution": "1080p", "source": "Blu-ray"}),
    ("Example.Anime.S01E05.1080p.CR.WEB-DL.AAC2.0.H.264-GROUP.mkv",
     {"release_group": "GROUP", "source": "Web", "video_codec": "H.264",
      "streaming_service": "Crunchy Roll"}),
])
def test_match001_filename_evidence(name, expected):
    from provider_hub.protocol import _anime_filename_release
    actual = _anime_filename_release(name)
    assert all(actual.get(k) == v for k, v in expected.items()), actual


def test_match001_unknown_and_conflicting_filename_evidence():
    from types import SimpleNamespace
    from provider_hub.protocol import _anime_filename_release, ansi2_local_release_evidence
    assert _anime_filename_release("[Judas]") == {}
    assert _anime_filename_release("AV1 Story - 05.mkv").get("video_codec") != "AV1"
    a = "[Judas] Example Anime - 05v2 [1080p][HEVC].mkv"
    b = "[SubsPlease] Example Anime - 05v3 [1080p][AVC].mkv"
    video = SimpleNamespace(name="/media/" + a, original_name=b, release_group="Keep")
    actual = ansi2_local_release_evidence(video)
    assert actual["resolution"] == "1080p"
    assert not {"video_release_version", "release_group", "video_codec"} & actual.keys()
    assert video.release_group == "Keep"


def test_match001_source_evidence_keeps_subtitle_revision_separate():
    from provider_hub.protocol import ansi2_source_release_evidence
    data = {"display": {"ansi2_declared_sync_token": "ASW", "page_version": "2",
                        "ansi2_file_metadata": {"original_filename": "Show - 05v3.ass",
                        "subtitle_format": "ass", "size_label": "240 KB",
                        "text_encoding": "utf-8-bom", "video_release_version": 3}}}
    assert ansi2_source_release_evidence(data) == {
        "declared_sync_group": "ASW", "subtitle_page_version": "2",
        "original_filename": "Show - 05v3.ass", "subtitle_format": "ass",
        "subtitle_size_label": "240 KB", "subtitle_text_encoding": "utf-8-bom",
    }
    data["display"]["ansi2_file_metadata"]["original_filename"] = "../Show.ass"
    assert ansi2_source_release_evidence(data) == {
        "declared_sync_group": "ASW", "subtitle_page_version": "2"}


@pytest.mark.parametrize("provider,version,expected", [
    ("ansi2", "0.1.21", True),
    ("ansi2", "0.1.20", False),
    ("ansi2", "0.1.22", False),
    ("other", "0.1.21", False),
])
def test_match001_release_evidence_exact_scope(monkeypatch, provider, version, expected):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from provider_hub.registry import HubProxyProvider
    from anime import runtime
    monkeypatch.setattr(runtime, "configured_runtime", lambda: None)
    worker = Mock()
    worker.request.return_value = SimpleNamespace(payload={"candidates": [{
        "provider": provider, "id": "test", "language": {"alpha3": "pol"},
        "provider_payload": {"provider": provider}, "matches": ["series", "season", "episode"],
        "release_info": "", "display": {
            "_ansi2_release_evidence": {"forged": True}, "ansi2_declared_sync_token": "ASW",
            "ansi2_file_metadata": {"original_filename": "Show.ass", "subtitle_format": "ass"},
        },
    }]}, events=[])
    proxy = HubProxyProvider(worker_client=worker)
    proxy.provider_name = provider
    proxy.manifest = SimpleNamespace(version=version)
    from subliminal_patch.core import Episode
    video = Episode("[ASW] Example Anime - 05v2 [1080p][HEVC].mkv", "Example Anime", 1, 5)
    video.original_name = video.name
    subtitle = proxy.list_subtitles(video, {Language("pol")})[0]
    assert hasattr(subtitle, "_ansi2_release_evidence") is expected
    if expected:
        assert subtitle._ansi2_release_evidence["local"]["video_release_version"] == 2
        assert subtitle._ansi2_release_evidence["source"]["declared_sync_group"] == "ASW"
        assert subtitle.get_matches(video) == {"series", "season", "episode"}
        assert "forged" not in subtitle._ansi2_release_evidence
    assert subtitle.provider_payload == {"provider": provider}


@pytest.mark.parametrize("suffix,expected", [
    ("[a1b2c3d4]", "A1B2C3D4"),
    ("[a1b2c3d4][A1B2C3D4]", "A1B2C3D4"),
    ("[a1b2c3d4][12345678]", None),
    ("[not-a-crc]", None),
])
def test_match001_declared_crc32(suffix, expected):
    from provider_hub.protocol import _anime_filename_release
    actual = _anime_filename_release(f"[Judas] Example Anime - 05 [1080p]{suffix}.mkv")
    assert actual.get("declared_crc32") == expected


@pytest.mark.parametrize("token,group,observed,legacy,expected", [
    ("ASW", "asw", "ASW", "", True),
    ("EMBER", "EMBER", "Ember", "", True),
    ("AnimeTime", "AnimeTime", "AnimeTime", None, True),
    ("New-Group_7", "new-group_7", "New-Group_7", "", True),
    ("ASW", "ASW", "EMBER", "", False),
    ("ASW", "ASW", None, "", False),
    ("ASW", None, "ASW", "", False),
    ("ASW", "ASW-extra", "ASW", "", False),
    ("AnimeTime", "Anime-Time", "Anime-Time", "", False),
    ("ASW", "ASW", "ASW", "Judas", False),
    ("ASW", "Judas", "Judas", "Judas", True),
    ("AV1", "AV1", "AV1", "", False),
    ("HEVC", "HEVC", "HEVC", "", False),
    ("x265", "x265", "x265", "", False),
    ("1080p", "1080p", "1080p", "", False),
    ("4K", "4K", "4K", "", False),
    ("10-bit", "10-bit", "10-bit", "", False),
    ("WEB-DL", "WEB-DL", "WEB-DL", "", False),
    ("AAC", "AAC", "AAC", "", False),
    ("A1B2C3D4", "A1B2C3D4", "A1B2C3D4", "", False),
    ("12345", "12345", "12345", "", False),
    ("v2", "v2", "v2", "", False),
    ("ASW EMBER", "ASW EMBER", "ASW EMBER", "", False),
    ("ASW", "ASW", "ASW", "malformed release", False),
])
def test_match002_native_group_scoring(token, group, observed, legacy, expected):
    from provider_hub.protocol import candidate_from_worker
    from subliminal_patch.score import ComputeScore

    video = _video()
    video.original_series = True
    video.release_group = group
    video.streaming_service = None
    base = {"series", "season", "episode"}
    subtitle = candidate_from_worker("ansi2", {
        "provider": "ansi2", "id": "test", "language": {"alpha3": "pol"},
        "provider_payload": {"provider": "ansi2"},
        "matches": sorted(base), "release_info": legacy,
        "display": {"_ansi2_release_evidence": {"forged": True}},
    })
    assert not hasattr(subtitle, "_ansi2_release_evidence")
    subtitle._ansi2_release_evidence = {
        "source": {"declared_sync_group": token},
        "local": {"release_group": observed},
    }
    wanted = base | ({"release_group"} if expected else set())
    scorer = ComputeScore()
    scorer.modifier = None
    scorer.ai_translated_penalty = None
    assert subtitle.get_matches(video) == wanted
    assert scorer(subtitle.get_matches(video), subtitle, video)[0] == (240 if expected else 220)
    assert subtitle.get_matches(video) == wanted


@pytest.mark.parametrize("provider,version,group,conflict,expected", [
    ("ansi2", "0.1.21", "ASW", False, True),
    ("ansi2", "0.1.21", "EMBER", False, True),
    ("ansi2", "0.1.21", "AnimeTime", False, True),
    ("ansi2", "0.1.21", "ASW", True, False),
    ("ansi2", "0.1.20", "ASW", False, False),
    ("ansi2", "0.1.22", "ASW", False, False),
    ("other", "0.1.21", "ASW", False, False),
])
def test_match002_proxy_evidence_scope(monkeypatch, provider, version, group, conflict, expected):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from anime import runtime
    from provider_hub.registry import HubProxyProvider
    from subliminal_patch.core import Episode

    monkeypatch.setattr(runtime, "configured_runtime", lambda: None)
    worker = Mock()
    worker.request.return_value = SimpleNamespace(payload={"candidates": [{
        "provider": provider, "id": "test", "language": {"alpha3": "pol"},
        "provider_payload": {"provider": provider, "file_id": "123"},
        "matches": ["series", "season", "episode"], "release_info": "",
        "display": {"ansi2_declared_sync_token": group,
                    "_ansi2_release_evidence": {"forged": True}},
    }]}, events=[])
    proxy = HubProxyProvider(worker_client=worker)
    proxy.provider_name = provider
    proxy.manifest = SimpleNamespace(version=version)
    video = Episode(f"[{group}] Example Anime - 05 [1080p][HEVC].mkv", "Example Anime", 1, 5)
    video.original_name = "[Other] Example Anime - 05 [1080p][HEVC].mkv" if conflict else video.name
    video.release_group = group
    sub = proxy.list_subtitles(video, {Language("pol")})[0]
    assert ("release_group" in sub.get_matches(video)) is expected
    assert sub.provider_payload == {"provider": provider, "file_id": "123"}
    assert video.release_group == group


@pytest.mark.parametrize("name,original,scene_group,expected", [
    ("Example Anime - S01E05 - Title.mkv", "", "ASW", "ASW"),
    ("[ASW] Example Anime - 05 [1080p].mkv", "", "ASW", "ASW"),
    ("[EMBER] Example Anime - 05 [1080p].mkv", "", "ASW", None),
    ("[ASW] Example Anime - 05 [1080p].mkv",
     "[EMBER] Example Anime - 05 [1080p].mkv", "ASW", None),
    ("Example Anime - S01E05 - Title.mkv", "", None, None),
    ("Example Anime - S01E05 - Title.mkv", "", "ASW EMBER", None),
    ("Example Anime - S01E05 - Title.mkv", "", "ASW\\nEMBER", None),
])
def test_match003_scene_evidence_respects_filename_conflicts(name, original, scene_group, expected):
    from types import SimpleNamespace
    from provider_hub.protocol import ansi2_local_release_evidence

    video = SimpleNamespace(name=name, original_name=original,
                            _ansi2_scene_release_group=scene_group, release_group="Keep")
    result = ansi2_local_release_evidence(video)
    assert result.get("release_group") == expected
    assert video.release_group == "Keep"
    assert video.original_name == original


@pytest.mark.parametrize("scene,native,group", [
    ("[Onalrie] Example Anime - S01E10 [1080p WEBRip AV1] {Tags:L0;V7;C3;A=ja;S=en;}.mkv", "S", "Onalrie"),
    ("[Ironclad] Example Anime - 01 [10bit.1080p.AV1].mkv", "AV1", "Ironclad"),
    ("[DKB] Example Anime - S01E18 [1080p][HEVC x265 10bit][Multi-Subs][weekly].mkv", "weekly", "DKB"),
    ("[Sokudo] Example Anime - 01 [1080p][AV1][multisub].mkv", "AV1", "Sokudo"),
])
def test_match003_native_scene_correction_is_local_and_nonmutating(scene, native, group):
    from provider_hub.protocol import ansi2_local_release_evidence, candidate_from_worker

    from subliminal_patch.core import Episode

    video = Episode("Example Anime - S01E01 - Title.mkv", "Example Anime", 1, 1)
    video.original_name = video.name
    video.release_group = native
    video._ansi2_disk_release_group = None
    video._ansi2_scene_release_group = native
    video._ansi2_scene_release_name = scene
    local = ansi2_local_release_evidence(video)
    assert local["release_group"] == group
    assert local["native_scene_group_correction"] == {"before": native, "after": group}
    sub = candidate_from_worker("ansi2", {
        "provider": "ansi2", "id": "test", "language": {"alpha3": "pol"},
        "provider_payload": {"provider": "ansi2"},
        "matches": ["series", "season", "episode"], "release_info": "",
    })
    sub._ansi2_release_evidence = {"source": {"declared_sync_group": group}, "local": local}
    assert "release_group" in sub.get_matches(video)
    assert video.release_group == native
    sub._ansi2_release_evidence["source"]["declared_sync_group"] = "Other"
    assert "release_group" not in sub.get_matches(video)
    sub._ansi2_release_evidence["source"]["declared_sync_group"] = group
    video.release_group = "DifferentRefiner"
    assert "release_group" not in sub.get_matches(video)
    video.release_group = native
    video._ansi2_disk_release_group = "DifferentDiskGroup"
    assert "native_scene_group_correction" not in ansi2_local_release_evidence(video)
    video._ansi2_disk_release_group = None
    video.original_name = "[Other] Example Anime - 01 [1080p].mkv"
    assert "release_group" not in ansi2_local_release_evidence(video)


@pytest.mark.parametrize("scene,native", [
    ("[Onalrie] Example Anime - 01 [1080p AV1].mkv", "Other"),
    ("[AV1] Example Anime - 01 [1080p AV1].mkv", "weekly"),
    ("[Ironclad] Example Anime - 01 [1080p].mkv", "AV1"),
    ("[DKB] Example Anime - 01 [1080p].mkv", "weekly"),
    ("[Onalrie] Example Anime - 01 [1080p].mkv", "S"),
    ("[Ironclad] Example Anime [1080p AV1].mkv", "AV1"),
])
def test_match003_does_not_force_group_on_unsupported_evidence(scene, native):
    from provider_hub.protocol import _ansi2_correct_scene_group

    assert _ansi2_correct_scene_group(scene, native) is None


@pytest.mark.parametrize("token", ["weekly", "HEVC10bit", "Hi10P", "TrueHD", "DTS-HD-MA", "1080p60"])
def test_match003_observed_technical_artifacts_stay_neutral(token):
    from provider_hub.protocol import _ansi2_extended_group_match

    evidence = {"source": {"declared_sync_group": token}, "local": {"release_group": token}}
    assert not _ansi2_extended_group_match(evidence, token)


@pytest.mark.parametrize("stored,native,scene,source,expected", [
    ("Ironclad", None, None, "Ironclad", True),
    ("Onalrie", "", None, "onalrie", True),
    ("Onalrie", "Onalrie", "Onalrie", "Onalrie", True),
    ("Onalrie", "Other", "Other", "Onalrie", False),
    ("Onalrie", None, None, "Ironclad", False),
    ("Ironclad", None, "Other", "Ironclad", False),
    ("weekly", None, None, "weekly", False),
    ("AV1", None, None, "AV1", False),
    (None, None, None, "Ironclad", False),
])
def test_match003_native_arr_group_without_scene(stored, native, scene, source, expected):
    from provider_hub.protocol import ansi2_local_release_evidence, candidate_from_worker
    from subliminal_patch.core import Episode

    video = Episode("Example Anime - S01E01 - Title.mkv", "Example Anime", 1, 1)
    video.release_group = native
    video._ansi2_scene_release_group = scene
    video._ansi2_arr_release_group = stored
    local = ansi2_local_release_evidence(video)
    sub = candidate_from_worker("ansi2", {
        "provider": "ansi2", "id": "test", "language": {"alpha3": "pol"},
        "provider_payload": {"provider": "ansi2"},
        "matches": ["series", "season", "episode"], "release_info": "",
    })
    sub._ansi2_release_evidence = {"source": {"declared_sync_group": source}, "local": local}
    assert ("release_group" in sub.get_matches(video)) is expected
    assert video.release_group == native
    assert video.original_name == video.name


def test_match003_stored_group_uses_unambiguous_file_owner(schema_session, monkeypatch):
    from app.database import TableArrInstances, TableEpisodes, TableShows
    from subtitles.refiners import database as refiner
    from subliminal_patch.core import Episode
    from utilities import path_mappings as mappings_module

    local_path = "/anime/example/s01e01.mkv"
    remote_a = "/remote-a/example/s01e01.mkv"
    remote_b = "/remote-b/example/s01e01.mkv"

    def owner(local, name, remote):
        return TableArrInstances(id=local, kind="sonarr", stable_key=name, name=name,
                                 enabled=1, is_default=int(local == 8), ip="127.0.0.1",
                                 port=8989, base_url="/", ssl=0, verify_ssl=0,
                                 http_timeout=60, api_key="fixture",
                                 path_mappings=f'[["{remote}", "/anime"]]')

    def show(local, instance):
        return TableShows(id=local, sonarrSeriesId=7, arr_instance_id=instance,
                          path="/anime/example", title="Example Anime", year="2026",
                          tvdbId=123, alternativeTitles="[]")

    def episode(local, parent, instance, upstream, number, group, path, file_id=9001):
        return TableEpisodes(id=local, series_id=parent, arr_instance_id=instance,
                             sonarrSeriesId=7, sonarrEpisodeId=upstream, path=path,
                             title="Pilot", season=1, episode=number, release_group=group,
                             episode_file_id=file_id)

    schema_session.add_all([owner(8, "a", "/remote-a"), owner(9, "b", "/remote-b")])
    schema_session.add_all([show(10, 8), show(20, 9)])
    schema_session.flush()
    schema_session.add_all([episode(11, 10, 8, 555, 1, "Ironclad", remote_a),
                            episode(21, 20, 9, 555, 1, "Onalrie", remote_b)])
    schema_session.flush()
    monkeypatch.setattr(refiner, "database", schema_session)
    # Exercise the actual existing per-instance mapping functions, with a
    # misleading global mapping that points at the other instance.
    import app.database as db_module
    monkeypatch.setattr(db_module, "database", schema_session)
    monkeypatch.setattr(mappings_module.path_mappings, "path_mapping_series",
                        [["/remote-b", "/anime"]])

    def get(instance):
        video = Episode(local_path, "Example Anime", 1, 1)
        video.release_group = None
        if instance is not None:
            video._ansi2_arr_owner = instance
        refiner.refine_from_db(local_path, video)
        assert video.release_group is None
        return video

    assert get(8)._ansi2_arr_release_group == "Ironclad"
    assert get(8).arr_instance_id == 8
    assert get(9)._ansi2_arr_release_group == "Onalrie"
    assert get(None)._ansi2_arr_release_group is None
    assert get(99)._ansi2_arr_release_group is None

    same_file = episode(12, 10, 8, 556, 2, "ironclad", remote_a)
    schema_session.add(same_file)
    schema_session.flush()
    assert get(8)._ansi2_arr_release_group.casefold() == "ironclad"
    same_file.release_group = "Other"
    schema_session.flush()
    assert get(8)._ansi2_arr_release_group is None
    same_file.release_group = "Ironclad"
    same_file.episode_file_id = 9002
    schema_session.flush()
    assert get(8)._ansi2_arr_release_group is None
    # A missing path in the requested instance must not fall through to B.
    schema_session.delete(same_file)
    schema_session.delete(schema_session.get(TableEpisodes, 11))
    schema_session.flush()
    assert get(8)._ansi2_arr_release_group is None
