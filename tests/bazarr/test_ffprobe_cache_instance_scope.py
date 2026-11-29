# coding=utf-8
"""The ffprobe metadata cache has to belong to one instance (#156).

``parse_video_metadata`` cached the parsed stream list against
``episode_file_id`` or ``movie_file_id`` alone. Those ids come from the arr
server, so two Sonarr or Radarr instances can hand out the same one for
different files. When they do, one instance reads the other's cached stream
list, and probing on either side overwrites the other's row.

Embedded-subtitle extraction picks a stream index out of that list, so a
collision selects the wrong track and translates a different subtitle than the
one asked for, with nothing in the log to say so.
"""
import pickle

import pytest
from sqlalchemy import select

from app.database import TableEpisodes, TableMovies, TableShows


def _cached(file_id, file_size, parser='ffprobe'):
    return pickle.dumps({
        'ffprobe': {'subtitle': [{'name': f'stream-for-{file_id}'}]},
        'mediainfo': {},
        'file_id': file_id,
        'file_size': file_size,
    }, pickle.HIGHEST_PROTOCOL)


@pytest.fixture
def two_instances(schema_session, monkeypatch):
    """Two episodes on different instances sharing one episode_file_id."""
    from app import database as db_module

    monkeypatch.setattr(db_module, 'database', schema_session)
    import utilities.video_analyzer as va
    monkeypatch.setattr(va, 'database', schema_session)
    monkeypatch.setattr(va.settings.general, 'embedded_subtitles_parser', 'ffprobe',
                        raising=False)

    schema_session.add_all([
        TableShows(id=1, arr_instance_id=1, sonarrSeriesId=1, title='S', path='/a', profileId=None),
        TableShows(id=2, arr_instance_id=2, sonarrSeriesId=1, title='S', path='/b', profileId=None),
    ])
    schema_session.flush()
    schema_session.add_all([
        TableEpisodes(id=1, arr_instance_id=1, series_id=1, sonarrSeriesId=1,
                      sonarrEpisodeId=1, title='E', path='/a/e.mkv', season=1, episode=1,
                      episode_file_id=500, file_size=111,
                      ffprobe_cache=_cached(500, 111)),
        TableEpisodes(id=2, arr_instance_id=2, series_id=2, sonarrSeriesId=1,
                      sonarrEpisodeId=1, title='E', path='/b/e.mkv', season=1, episode=1,
                      episode_file_id=500, file_size=111,
                      ffprobe_cache=_cached(500, 111)),
    ])
    schema_session.commit()
    return schema_session


def test_the_cache_read_is_scoped_to_the_owning_instance(two_instances, monkeypatch):
    """Without scoping, first() returns whichever row the database felt like."""
    import utilities.video_analyzer as va

    # Give the two rows distinguishable cached payloads.
    two_instances.execute(
        TableEpisodes.__table__.update()
        .where(TableEpisodes.id == 2)
        .values(ffprobe_cache=pickle.dumps({
            'ffprobe': {'subtitle': [{'name': 'second-instance'}]},
            'mediainfo': {}, 'file_id': 500, 'file_size': 111,
        }, pickle.HIGHEST_PROTOCOL)))
    two_instances.commit()

    data = va.parse_video_metadata('/b/e.mkv', 111, episode_file_id=500,
                                   arr_instance_id=2, use_cache=True)

    assert data['ffprobe']['subtitle'][0]['name'] == 'second-instance'


def test_probing_one_instance_leaves_the_other_cache_alone(two_instances, monkeypatch,
                                                          tmp_path):
    """The write half of the scoping, which is the half that corrupts data.

    Two things this test has to get right or it asserts nothing at all.
    ``get_binary`` is imported INSIDE ``parse_video_metadata``, so patching the
    name on ``video_analyzer`` has no effect; it has to be patched on
    ``utilities.binaries``. And the function returns early when the video file
    does not exist, before it ever probes or writes. Miss either and the
    "other instance untouched" assertion passes because nothing was written to
    anything, which is why the probed row is asserted too.
    """
    import utilities.binaries as binaries
    import utilities.video_analyzer as va

    video = tmp_path / 'e.mkv'
    video.write_bytes(b'stand-in, knowit is stubbed out')

    monkeypatch.setattr(va, 'know', lambda *a, **kw: {'subtitle': [{'name': 'freshly-probed'}]})
    monkeypatch.setattr(binaries, 'get_binary', lambda name: '/usr/bin/ffprobe')

    va.parse_video_metadata(str(video), 999, episode_file_id=500,
                            arr_instance_id=1, use_cache=False)

    probed = two_instances.execute(
        select(TableEpisodes.ffprobe_cache).where(TableEpisodes.id == 1)).scalar()
    assert pickle.loads(probed)['ffprobe']['subtitle'][0]['name'] == 'freshly-probed', \
        'the probe never reached the cache write, so this test proves nothing'

    untouched = two_instances.execute(
        select(TableEpisodes.ffprobe_cache).where(TableEpisodes.id == 2)).scalar()
    assert pickle.loads(untouched)['file_size'] == 111, \
        "the other instance's cached metadata was overwritten"


def test_without_an_instance_the_behaviour_is_unchanged(two_instances, monkeypatch):
    """A single-instance install passes None and must read exactly as before."""
    import utilities.video_analyzer as va

    data = va.parse_video_metadata('/a/e.mkv', 111, episode_file_id=500, use_cache=True)

    assert data is not None
    assert data['file_id'] == 500


def test_the_movie_cache_is_scoped_too(schema_session, monkeypatch):
    import utilities.video_analyzer as va

    monkeypatch.setattr(va, 'database', schema_session)
    monkeypatch.setattr(va.settings.general, 'embedded_subtitles_parser', 'ffprobe',
                        raising=False)

    schema_session.add_all([
        TableMovies(id=1, arr_instance_id=1, radarrId=1, title='M', path='/a/m.mkv',
                    tmdbId='1', movie_file_id=700, file_size=222,
                    ffprobe_cache=pickle.dumps({
                        'ffprobe': {'subtitle': [{'name': 'first'}]}, 'mediainfo': {},
                        'file_id': 700, 'file_size': 222}, pickle.HIGHEST_PROTOCOL)),
        TableMovies(id=2, arr_instance_id=2, radarrId=1, title='M', path='/b/m.mkv',
                    tmdbId='2', movie_file_id=700, file_size=222,
                    ffprobe_cache=pickle.dumps({
                        'ffprobe': {'subtitle': [{'name': 'second'}]}, 'mediainfo': {},
                        'file_id': 700, 'file_size': 222}, pickle.HIGHEST_PROTOCOL)),
    ])
    schema_session.commit()

    data = va.parse_video_metadata('/b/m.mkv', 222, movie_file_id=700,
                                   arr_instance_id=2, use_cache=True)

    assert data['ffprobe']['subtitle'][0]['name'] == 'second'



def test_verified_cache_requires_local_identity(two_instances, monkeypatch, tmp_path):
    import os
    from utilities import binaries
    from utilities import video_analyzer as va

    file = tmp_path / 'sample.mkv'
    file.write_bytes(b'old')
    calls = []

    def probe(**kwargs):
        calls.append(kwargs['video_path'])
        return {'subtitle': [{'name': 'fresh'}]}

    monkeypatch.setattr(va, 'know', probe)
    monkeypatch.setattr(binaries, 'get_binary', lambda name: '/usr/bin/' + name)

    def scan(owner=1, cache=True):
        return va.parse_video_metadata(str(file), 111, episode_file_id=500,
                                       arr_instance_id=owner, use_cache=cache,
                                       verified_cache=True)

    # Legacy cache has no identity and must not satisfy Quick Scan.
    assert scan()['ffprobe']['subtitle'][0]['name'] == 'fresh'
    assert len(calls) == 1
    assert scan()['local_probe_identity'] == va._local_probe_identity(str(file))
    assert len(calls) == 1
    # Same size, same Arr id, preserved mtime: replacement changes inode/ctime.
    replacement = tmp_path / 'replacement.mkv'
    replacement.write_bytes(b'new')
    old = file.stat()
    os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
    os.replace(replacement, file)
    scan()
    assert len(calls) == 2
    # A different owner must not borrow this verified cache.
    scan(owner=2)
    assert len(calls) == 3
    scan(owner=2)
    assert len(calls) == 3
    # Explicit deep probe must bypass a verified cache.
    scan(owner=2, cache=False)
    assert len(calls) == 4


def test_verified_cache_does_not_certify_changed_file(two_instances, monkeypatch, tmp_path):
    from utilities import binaries
    from utilities import video_analyzer as va

    file = tmp_path / 'sample.mkv'
    file.write_bytes(b'original')

    def probe(**kwargs):
        file.write_bytes(b'changed-during-probe')
        return {'subtitle': [{'name': 'fresh'}]}

    monkeypatch.setattr(va, 'know', probe)
    monkeypatch.setattr(binaries, 'get_binary', lambda name: '/usr/bin/' + name)
    before = two_instances.execute(select(TableEpisodes.id, TableEpisodes.ffprobe_cache)
                                   .order_by(TableEpisodes.id)).all()
    with pytest.raises(va.QuickScanAborted, match="changed during"):
        va.parse_video_metadata(str(file), 111, episode_file_id=500,
                                arr_instance_id=1, verified_cache=True)
    after = two_instances.execute(select(TableEpisodes.id, TableEpisodes.ffprobe_cache)
                                  .order_by(TableEpisodes.id)).all()
    assert before == after
    assert va._local_probe_identity(str(tmp_path / 'missing.mkv')) is None
    assert va._local_probe_identity(str(tmp_path)) is None
    assert va._local_probe_identity('https://example.invalid/video') is None
    stream = tmp_path / 'sample.strm'
    stream.write_text('https://example.invalid/video')
    assert va._local_probe_identity(str(stream)) is None

@pytest.mark.parametrize("probe_failure", [False, True])
def test_verified_cache_abort_preserves_subtitle_publication(two_instances, monkeypatch, tmp_path, probe_failure):
    from utilities import binaries
    from utilities import video_analyzer as va
    from subtitles.indexer import series
    from unittest.mock import Mock

    file = tmp_path / 'sample.mkv'
    file.write_bytes(b'original')
    monkeypatch.setattr(series, 'database', two_instances)
    monkeypatch.setattr(series.settings.general, 'use_embedded_subs', True, raising=False)
    monkeypatch.setattr(binaries, 'get_binary', lambda name: '/usr/bin/' + name)

    def probe(**kwargs):
        if probe_failure:
            raise va.KnowitException('synthetic failure')
        file.write_bytes(b'replaced-during-probe')
        return {'subtitle': [{'name': 'stale'}]}

    monkeypatch.setattr(va, 'know', probe)
    external = Mock()
    missing = Mock()
    history = Mock()
    monkeypatch.setattr(series, 'search_external_subtitles', external)
    monkeypatch.setattr(series, 'list_missing_subtitles', missing)
    monkeypatch.setattr(series, '_log_embedded_history', history)
    stmt = select(TableEpisodes.id, TableEpisodes.ffprobe_cache, TableEpisodes.subtitles,
                  TableEpisodes.missing_subtitles).order_by(TableEpisodes.id)
    before = two_instances.execute(stmt).all()
    with pytest.raises(va.QuickScanAborted):
        series.store_subtitles('/a/e.mkv', str(file), arr_instance_id=1, verified_cache=True)
    assert two_instances.execute(stmt).all() == before
    external.assert_not_called()
    missing.assert_not_called()
    history.assert_not_called()
