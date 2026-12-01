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

from app.database import TableArrInstances, TableEpisodes, TableMovies, TableShows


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
        TableArrInstances(id=1, kind="sonarr", stable_key="a", name="A", port=8989),
        TableArrInstances(id=2, kind="sonarr", stable_key="b", name="B", port=8989),
    ])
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
    monkeypatch.setattr(series.path_mappings, 'path_replace_instance', lambda *args: str(file))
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

@pytest.fixture
def quick_publication(tmp_path, monkeypatch, languages_loaded):
    """Real AUTOCOMMIT database, independently visible writes, no Arr/network."""
    import json
    from sqlalchemy import create_engine
    from sqlalchemy.orm import scoped_session, sessionmaker
    from sqlalchemy.pool import NullPool
    from app import database as db
    from subtitles.indexer import series
    from utilities import video_analyzer as va, binaries
    from types import SimpleNamespace

    engine = create_engine("sqlite:///" + str(tmp_path / 'publication.db'),
                           isolation_level='AUTOCOMMIT', poolclass=NullPool)
    db.Base.metadata.create_all(engine)
    session = scoped_session(sessionmaker(bind=engine, expire_on_commit=False))
    video = tmp_path / 'sample.mkv'
    video.write_bytes(b'original')
    path = '/remote/sample.mkv'
    with engine.begin() as con:
        con.execute(TableArrInstances.__table__.insert(), [
            dict(id=1, kind='sonarr', stable_key='a', name='A', port=8989),
            dict(id=2, kind='sonarr', stable_key='b', name='B', port=8989)])
        con.execute(db.TableLanguagesProfiles.__table__.insert(), dict(
            profileId=1, name='English', items=json.dumps([
                dict(id=1, language='en', forced='False', hi='False')])))
        con.execute(TableShows.__table__.insert(), [
            dict(id=1, arr_instance_id=1, sonarrSeriesId=1, title='S', path='/remote', profileId=1),
            dict(id=2, arr_instance_id=2, sonarrSeriesId=1, title='S', path='/remote', profileId=1)])
        con.execute(TableEpisodes.__table__.insert(), [
            dict(id=i, arr_instance_id=owner, series_id=owner, sonarrSeriesId=1,
                 sonarrEpisodeId=ep, title='E', path=path, season=1, episode=ep,
                 episode_file_id=500, file_size=8, subtitles='[]',
                 missing_subtitles="['en']", failedAttempts='[]', ffprobe_cache=_cached(500, 8))
            for i, owner, ep in [(1, 1, 1), (2, 2, 1), (3, 1, 2)]])
    monkeypatch.setattr(db, 'database', session)
    monkeypatch.setattr(series, 'database', session)
    monkeypatch.setattr(va, 'database', session)
    from sonarr import history
    monkeypatch.setattr(history, 'database', session)
    mapping = [str(video)]
    monkeypatch.setattr(series.path_mappings, 'path_replace_instance', lambda *args: mapping[0])
    monkeypatch.setattr(series.path_mappings, 'path_replace_reverse_instance', lambda path, *args: path)
    for name, value in dict(use_embedded_subs=True, embedded_subtitles_parser='ffprobe',
                            ignore_ass_subs=False, ignore_pgs_subs=False, ignore_vobsub_subs=False,
                            default_und_embedded_subtitles_lang='', single_language=False,
                            subfolder='current', subfolder_custom='', adaptive_searching_max_age=0).items():
        monkeypatch.setattr(series.settings.general, name, value, raising=False)
    monkeypatch.setattr(binaries, 'get_binary', lambda name: '/usr/bin/' + name)
    from babelfish import Language
    probes = []
    def probe(**kwargs):
        probes.append(kwargs['video_path'])
        return {'subtitle': [{'language': Language('eng'), 'format': 'srt', 'name': 'English'}]}
    monkeypatch.setattr(va, 'know', probe)
    monkeypatch.setattr(series, 'search_external_subtitles', lambda *a, **kw: {})
    monkeypatch.setattr(series, 'add_sync_engine_outputs', lambda folder, subs, **kw: subs)
    monkeypatch.setattr(series, 'add_combined_outputs', lambda folder, subs, **kw: subs)
    monkeypatch.setattr(series, 'guess_external_subtitles', lambda folder, subs, *a: subs)
    monkeypatch.setattr(series, 'get_language_set', lambda: {Language('eng')})
    events = []
    monkeypatch.setattr(series, 'event_stream', lambda **event: events.append(event))
    monkeypatch.setattr(history, 'event_stream', lambda **event: events.append(event))

    def evidence():
        with engine.connect() as con:
            return (
                con.execute(select(TableEpisodes.id, TableEpisodes.ffprobe_cache, TableEpisodes.subtitles,
                                   TableEpisodes.missing_subtitles).order_by(TableEpisodes.id)).all(),
                con.execute(select(db.TableHistory.__table__)).all(),
            )

    try:
        yield SimpleNamespace(engine=engine, series=series, va=va, video=video,
                              path=path, mapping=mapping, evidence=evidence, probes=probes, events=events,
                              scan=lambda: series.store_subtitles(path, str(video), arr_instance_id=1,
                                                                   verified_cache=True))
    finally:
        session.remove()
        engine.dispose()


@pytest.mark.parametrize("race", ["file", "file_id", "owner", "mapping", "new_episode", "legacy_write"])
def test_quick_scan_aborts_before_publication(quick_publication, monkeypatch, race):
    q = quick_publication
    from sqlalchemy import update
    before = q.evidence()

    def external(*args, **kwargs):
        if race == "file":
            q.video.write_bytes(b'changed after probe')
        elif race == "mapping":
            q.mapping[0] = str(q.video.with_name('another.mkv'))
        else:
            with q.engine.begin() as con:
                if race == "file_id":
                    con.execute(update(TableEpisodes).where(TableEpisodes.id == 1).values(episode_file_id=501))
                elif race == "owner":
                    con.execute(update(TableArrInstances).where(TableArrInstances.id == 1).values(enabled=0))
                elif race == "legacy_write":
                    con.execute(update(TableEpisodes).where(TableEpisodes.id == 1).values(
                        subtitles="[['pl', None, None]]"))
                elif race == "new_episode":
                    con.execute(TableEpisodes.__table__.insert(), dict(
                        id=4, arr_instance_id=1, series_id=1, sonarrSeriesId=1, sonarrEpisodeId=4,
                        path=q.path, title='new', season=1, episode=4, episode_file_id=500, file_size=8,
                        subtitles='[]', missing_subtitles="['en']", ffprobe_cache=_cached(500, 8)))
        return {}

    monkeypatch.setattr(q.series, 'search_external_subtitles', external)
    with pytest.raises(q.va.QuickScanAborted):
        q.scan()
    assert q.probes == [str(q.video)]
    after = q.evidence()
    assert not q.events and not after[1]
    if race == "new_episode":
        assert after[0][:3] == before[0] and len(after[0]) == 4
    elif race == "legacy_write":
        assert after[0][0].subtitles == "[['pl', None, None]]"
        assert after[0][0].ffprobe_cache == before[0][0].ffprobe_cache
        assert after[0][0].missing_subtitles == before[0][0].missing_subtitles
        assert after[0][1:] == before[0][1:]
    else:
        assert after == before


def test_quick_scan_rolls_back_after_missing_and_history(quick_publication, monkeypatch):
    q = quick_publication
    before = q.evidence()
    real = q.series._log_embedded_history

    def history(*args, **kwargs):
        real(*args, **kwargs)
        q.video.write_bytes(b'changed during publication')

    monkeypatch.setattr(q.series, '_log_embedded_history', history)
    with pytest.raises(q.va.QuickScanAborted, match="changed before publication"):
        q.scan()
    assert q.evidence() == before
    assert not q.events
    assert q.probes == [str(q.video)]


def test_quick_scan_commit_profile_and_history_for_shared_file(quick_publication):
    q = quick_publication
    before = q.evidence()
    assert q.scan() == [['en', None, None]]
    assert q.scan() == [['en', None, None]]
    rows, history = q.evidence()
    assert q.probes == [str(q.video)]
    assert rows[1] == before[0][1]  # identical upstream file id, different owner
    for row in (rows[0], rows[2]):
        assert row.subtitles == "[['en', None, None]]"
        assert row.missing_subtitles == '[]'
        assert pickle.loads(row.ffprobe_cache)['local_probe_identity'] == q.va._local_probe_identity(str(q.video))
    assert len(history) == 2
    assert {row.episode_id for row in history} == {1, 3}
    assert all(row.arr_instance_id == 1 and row.language == 'en' and row.action == 7 for row in history)
    assert {event['payload'] for event in q.events if event['type'] == 'episode'} == {1, 3}

def test_quick_scan_partial_preserves_missing_shared_episodes(quick_publication, monkeypatch):
    q = quick_publication
    missing = '/remote/renamed.mkv'
    local_missing = q.video.with_name('renamed.mkv')
    with q.engine.begin() as con:
        con.execute(TableEpisodes.__table__.insert(), [
            dict(id=i, arr_instance_id=1, series_id=1, sonarrSeriesId=1,
                 sonarrEpisodeId=i, title='Missing', path=missing, season=1, episode=i,
                 episode_file_id=600, file_size=8, subtitles="[['pl', None, None]]",
                 missing_subtitles="['en']", failedAttempts='[]', ffprobe_cache=_cached(600, 8))
            for i in (4, 5)])
    monkeypatch.setattr(q.series.path_mappings, 'path_replace_instance',
                        lambda path, *args: str(local_missing if path == missing else q.video))
    before = q.evidence()
    progress = []
    report = q.series.series_scan_subtitles(1, 1, quick=True, progress=lambda *args: progress.append(args))
    assert report == dict(total=4, scanned=2, skipped=2, reasons={'missing_file': 2})
    after, history = q.evidence()
    assert after[1] == before[0][1]
    assert after[3:] == before[0][3:]
    assert {row.episode_id for row in history} == {1, 3}
    assert q.probes == [str(q.video)]
    assert progress[0][:2] == (0, 4) and progress[-1][:2] == (4, 4)
    assert all(a[0] <= b[0] for a, b in zip(progress, progress[1:]))


@pytest.mark.parametrize('changes', [1, 2])
def test_quick_scan_retries_only_changed_probe(quick_publication, monkeypatch, changes):
    q = quick_publication
    real = q.va.know
    before = q.evidence()

    def changing(**kwargs):
        data = real(**kwargs)
        if len(q.probes) <= changes:
            q.video.write_bytes(b'new content' + bytes([len(q.probes)]))
        return data

    monkeypatch.setattr(q.va, 'know', changing)
    report = q.series.series_scan_subtitles(1, 1, quick=True)
    assert len(q.probes) == 2
    if changes == 2:
        assert report == dict(total=2, scanned=0, skipped=2, reasons={'changed_video': 2})
        assert q.evidence() == before
        assert not q.events
    else:
        assert report == dict(total=2, scanned=2, skipped=0, reasons={})
        assert len(q.evidence()[1]) == 2


def test_quick_scan_missing_directory_is_not_a_skippable_file(quick_publication):
    q = quick_publication
    q.mapping[0] = str(q.video.parent / 'offline' / 'sample.mkv')
    before = q.evidence()
    with pytest.raises(q.va.QuickScanAborted, match='directory is unavailable'):
        q.series.series_scan_subtitles(1, 1, quick=True)
    assert q.evidence() == before and not q.probes and not q.events


def test_quick_scan_retry_never_follows_changed_mapping(quick_publication, monkeypatch):
    q = quick_publication
    before = q.evidence()
    real = q.va.know
    other = q.video.with_name('other.mkv')
    other.write_bytes(b'other video')

    def changing(**kwargs):
        result = real(**kwargs)
        q.video.write_bytes(b'changed video')
        q.mapping[0] = str(other)
        return result

    monkeypatch.setattr(q.va, 'know', changing)
    with pytest.raises(q.va.QuickScanAborted, match='mapping changed'):
        q.series.series_scan_subtitles(1, 1, quick=True)
    assert q.probes == [str(q.video)]
    assert q.evidence() == before and not q.events


def test_quick_scan_cancellation_preserves_unvisited_file(quick_publication, monkeypatch):
    from app.jobs_queue import JobCancelled
    q = quick_publication
    other = q.video.with_name('other.mkv')
    other.write_bytes(b'original')
    path = '/remote/other.mkv'
    with q.engine.begin() as con:
        con.execute(TableEpisodes.__table__.insert(), dict(
            id=4, arr_instance_id=1, series_id=1, sonarrSeriesId=1, sonarrEpisodeId=4,
            title='Unvisited', path=path, season=1, episode=4, episode_file_id=600,
            file_size=8, subtitles="[['pl', None, None]]", missing_subtitles="['en']",
            failedAttempts='[]', ffprobe_cache=_cached(600, 8)))
    monkeypatch.setattr(q.series.path_mappings, 'path_replace_instance',
                        lambda path, *args: str(other if path == '/remote/other.mkv' else q.video))
    before = q.evidence()

    def cancel(value, total, message):
        if value == 2:
            raise JobCancelled()

    with pytest.raises(JobCancelled):
        q.series.series_scan_subtitles(1, 1, quick=True, progress=cancel)
    after, history = q.evidence()
    assert after[-1] == before[0][-1]
    assert after[1] == before[0][1]
    assert {row.episode_id for row in history} == {1, 3}
    assert q.probes == [str(q.video)]

@pytest.mark.parametrize("change", ["mapping", "owner"])
@pytest.mark.parametrize("phase", ["initial_stat", "after_probe", "before_publication"])
def test_quick_scan_scope_change_cannot_be_hidden_by_missing_file(quick_publication, monkeypatch, change, phase):
    from sqlalchemy import update
    q = quick_publication
    before = q.evidence()
    other = q.video.with_name('different.mkv')
    other.write_bytes(b'new file')
    real_stat = q.va.os.stat
    real_probe = q.va.know
    triggered = False

    def mutate():
        nonlocal triggered
        assert not triggered
        triggered = True
        q.video.unlink()
        if change == 'mapping':
            q.mapping[0] = str(other)
        else:
            with q.engine.begin() as con:
                con.execute(update(TableArrInstances).where(TableArrInstances.id == 1).values(enabled=0))

    def initial_stat(path, *args, **kwargs):
        if not triggered and str(path) == str(q.video):
            mutate()
        return real_stat(path, *args, **kwargs)

    def probe(**kwargs):
        result = real_probe(**kwargs)
        mutate()
        return result

    def external(*args, **kwargs):
        mutate()
        return {}

    if phase == 'initial_stat':
        monkeypatch.setattr(q.va.os, 'stat', initial_stat)
    elif phase == 'after_probe':
        monkeypatch.setattr(q.va, 'know', probe)
    else:
        monkeypatch.setattr(q.series, 'search_external_subtitles', external)
    with pytest.raises(q.va.QuickScanAborted, match='mapping changed|owner or episode changed') as error:
        q.series.series_scan_subtitles(1, 1, quick=True)
    assert type(error.value) is q.va.QuickScanAborted
    assert triggered and q.evidence() == before and not q.events
    assert len(q.probes) == (0 if phase == 'initial_stat' else 1)


@pytest.mark.parametrize("kind", ["permission", "eio"])
@pytest.mark.parametrize("phase", ["probe_recheck", "cache_recheck", "publication_recheck"])
def test_quick_scan_storage_error_is_neither_retry_nor_skip(quick_publication, monkeypatch, kind, phase):
    import errno
    q = quick_publication
    if phase == 'cache_recheck':
        q.scan()
        q.probes.clear()
        q.events.clear()
    before = q.evidence()
    real_stat = q.va.os.stat
    real_probe = q.va.know
    real_cache = q.va._verified_episode_cache
    armed = False
    faults = []

    def stat_video(path, *args, **kwargs):
        if armed and str(path) == str(q.video):
            faults.append(path)
            if kind == 'permission':
                raise PermissionError(errno.EACCES, 'synthetic')
            raise OSError(errno.EIO, 'synthetic')
        return real_stat(path, *args, **kwargs)

    def probe(**kwargs):
        nonlocal armed
        result = real_probe(**kwargs)
        armed = True
        return result

    def cache(*args):
        nonlocal armed
        result = real_cache(*args)
        if result:
            armed = True
        return result

    def external(*args, **kwargs):
        nonlocal armed
        armed = True
        return {}

    monkeypatch.setattr(q.va.os, 'stat', stat_video)
    if phase == 'probe_recheck':
        monkeypatch.setattr(q.va, 'know', probe)
    elif phase == 'cache_recheck':
        monkeypatch.setattr(q.va, '_verified_episode_cache', cache)
    else:
        monkeypatch.setattr(q.series, 'search_external_subtitles', external)
    with pytest.raises(q.va.QuickScanAborted, match='permission denied|I/O or device error') as error:
        q.series.series_scan_subtitles(1, 1, quick=True)
    assert type(error.value) is q.va.QuickScanAborted
    assert len(faults) == 1 and q.evidence() == before and not q.events
    assert len(q.probes) == (0 if phase == 'cache_recheck' else 1)


def test_quick_scan_rejects_changed_group_before_counting_it(quick_publication):
    q = quick_publication
    before = q.evidence()

    def progress(value, total, message):
        if message == 'Checking episode files':
            with q.engine.begin() as con:
                con.execute(TableEpisodes.__table__.insert(), dict(
                    id=4, arr_instance_id=1, series_id=1, sonarrSeriesId=1, sonarrEpisodeId=4,
                    path=q.path, title='New', season=1, episode=4, episode_file_id=500, file_size=8,
                    subtitles='[]', missing_subtitles="['en']", ffprobe_cache=_cached(500, 8)))

    with pytest.raises(q.va.QuickScanAborted, match='episode group changed'):
        q.series.series_scan_subtitles(1, 1, quick=True, progress=progress)
    after = q.evidence()
    assert after[0][:3] == before[0] and len(after[0]) == 4
    assert after[1] == before[1] and not q.probes and not q.events


def test_quick_scan_missing_after_probe_without_scope_change_is_not_retried(quick_publication, monkeypatch):
    q = quick_publication
    real_probe = q.va.know
    before = q.evidence()

    def probe(**kwargs):
        result = real_probe(**kwargs)
        q.video.unlink()
        return result

    monkeypatch.setattr(q.va, 'know', probe)
    report = q.series.series_scan_subtitles(1, 1, quick=True)
    assert report == dict(total=2, scanned=0, skipped=2, reasons={'missing_file': 2})
    assert q.probes == [str(q.video)] and q.evidence() == before and not q.events
