"""Isolated series scan benchmark. Run inside the pinned Bazarr runtime.

No production DB, credentials, media or network. Measures the direct scan
function, not queue wait, HTTP or UI. SQL timings exclude result fetching;
stage timings are nested and must not be added to each other.
"""
import argparse
import ast
import collections
import json
import os
import pathlib
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]


def child(args):
    with tempfile.TemporaryDirectory(prefix='bzp-scan-') as tmp:
        root = pathlib.Path(tmp)
        config = root / 'config-root'
        for name in ('db', 'config', 'log', 'backup', 'cache', 'restore'):
            (config / name).mkdir(parents=True)
        os.environ.update(BAZARR_CONFIG_DIR=str(config), NO_CLI='true',
                          BAZARR_VERSION='test', SZ_USER_AGENT='test',
                          POSTGRES_ENABLED='false')
        sys.path[:0] = [str(ROOT / 'bazarr'), str(ROOT / 'custom_libs')]
        import sqlalchemy as sa
        from app import database as db
        from app.config import settings
        from languages import get_languages as langs
        db.Base.metadata.create_all(db.engine)
        from subtitles.indexer import series as scan
        from utilities import video_analyzer as video
        from sonarr import history
        from subzero.language import Language
        media = root / 'media'
        media.mkdir()
        srt = root / 'embedded.srt'
        srt.write_text('1\n00:00:00,000 --> 00:00:00,900\nSynthetic subtitle.\n',
                       encoding='utf-8')
        template = root / 'sample.mkv'
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi',
                        '-i', 'color=c=black:s=64x64:r=10:d=1',
                        '-i', str(srt), '-map', '0:v', '-map', '1:s',
                        '-c:v', 'mpeg4', '-c:s', 'srt',
                        '-metadata:s:s:0', 'language=eng', str(template)],
                       check=True, timeout=30)
        langs.languages_dict = [
            {'code2': 'en', 'code3': 'eng', 'code3b': None, 'name': 'English'},
            {'code2': 'pl', 'code3': 'pol', 'code3b': None, 'name': 'Polish'},
        ]
        settings.general.use_embedded_subs = True
        settings.general.embedded_subtitles_parser = 'ffprobe'
        settings.general.subfolder = 'current'
        settings.general.single_language = False
        settings.general.ignore_ass_subs = False
        settings.general.ignore_pgs_subs = False
        settings.general.ignore_vobsub_subs = False
        shows = db.TableShows.__table__
        episodes = db.TableEpisodes.__table__
        with db.engine.begin() as con:
            if args.mode == 'unindexed':
                con.exec_driver_sql('DROP INDEX IF EXISTS ix_table_episodes_instance_path')
            con.execute(shows.insert(), [
                dict(id=1, arr_instance_id=1, sonarrSeriesId=1, title='Synthetic',
                     path=str(media)),
                dict(id=2, arr_instance_id=1, sonarrSeriesId=2, title='Filler',
                     path='/synthetic/filler')])
            rows = []
            for i in range(1, args.episodes + 1):
                path = media / f'Synthetic.S01E{i:02d}.mkv'
                shutil.copyfile(template, path)
                path.with_suffix('.pl.srt').write_text(srt.read_text(), encoding='utf-8')
                rows.append(dict(id=i, arr_instance_id=1, series_id=1, sonarrSeriesId=1,
                                 sonarrEpisodeId=i, title=f'Episode {i}', path=str(path),
                                 season=1, episode=i, episode_file_id=i,
                                 file_size=path.stat().st_size, subtitles='[]'))
            con.execute(episodes.insert(), rows)
            con.execute(episodes.insert(), [
                dict(id=i, arr_instance_id=1, series_id=2, sonarrSeriesId=2,
                     sonarrEpisodeId=i, title='Filler', path=f'/synthetic/filler/{i}.mkv',
                     season=1, episode=i, episode_file_id=i, file_size=1, subtitles='[]')
                for i in range(args.episodes + 1, args.library_size + 1)])
        samples = collections.defaultdict(list)
        sql_start = {}
        def before(conn, cursor, statement, parameters, context, executemany):
            sql_start[id(context)] = time.perf_counter_ns()
        def after(conn, cursor, statement, parameters, context, executemany):
            start = sql_start.pop(id(context))
            kind = statement.lstrip().split(None, 1)[0].upper()
            samples['sql_' + kind.lower()].append((time.perf_counter_ns() - start)/1e6)
        def timed(name, fn):
            def wrapper(*a, **kw):
                start = time.perf_counter_ns()
                try:
                    return fn(*a, **kw)
                finally:
                    samples[name].append((time.perf_counter_ns() - start)/1e6)
            return wrapper
        def stats(values):
            ordered = sorted(values)
            return dict(count=len(values), median_ms=round(statistics.median(values), 3),
                        p95_ms=round(ordered[max(0, (95*len(ordered)+99)//100-1)], 3),
                        total_ms=round(sum(values), 3))
        output = []
        # Actual indexer and parser, real sidecars and DB; only mapping and
        # notification delivery are substituted (no Sonarr or frontend).
        from contextlib import ExitStack
        with ExitStack() as stack:
            for module in (scan, history):
                stack.enter_context(patch.object(module, 'event_stream', lambda *a, **k: None))
            stack.enter_context(patch.object(scan.path_mappings, 'path_replace_instance', lambda p,*a: p))
            stack.enter_context(patch.object(scan.path_mappings, 'path_replace_reverse_instance', lambda p,*a: p))
            stack.enter_context(patch.object(scan, 'get_language_set',
                                            lambda: {Language.fromietf('en'), Language.fromietf('pl')}))
            for name in ('store_subtitles', 'embedded_subs_reader', 'search_external_subtitles',
                         'add_sync_engine_outputs', 'add_combined_outputs', 'guess_external_subtitles',
                         'list_missing_subtitles', '_log_embedded_history'):
                stack.enter_context(patch.object(scan, name, timed(name, getattr(scan, name))))
            stack.enter_context(patch.object(video, 'know', timed('knowit_probe', video.know)))
            phases = ('cold', 'repeat_manual')
            if args.quick_check:
                phases += ('quick_seed', 'quick_hit', 'quick_sidecar_removed',
                           'quick_replaced', 'deep_after_quick')
            for phase in phases:
                first = media / 'Synthetic.S01E01.mkv'
                sidecar = first.with_suffix('.pl.srt')
                if phase == 'quick_sidecar_removed':
                    sidecar.unlink()
                if phase == 'quick_replaced':
                    replacement = root / 'replacement.mkv'
                    shutil.copyfile(template, replacement)
                    os.replace(replacement, first)
                    sidecar.write_text(srt.read_text(), encoding='utf-8')
                samples.clear()
                sa.event.listen(db.engine, 'before_cursor_execute', before)
                sa.event.listen(db.engine, 'after_cursor_execute', after)
                try:
                    start = time.perf_counter_ns()
                    scan.series_scan_subtitles(1, arr_instance_id=1, quick=phase.startswith('quick_'))
                    wall = (time.perf_counter_ns()-start)/1e6
                finally:
                    sa.event.remove(db.engine, 'before_cursor_execute', before)
                    sa.event.remove(db.engine, 'after_cursor_execute', after)
                results = db.database.execute(sa.select(episodes.c.id, episodes.c.subtitles, episodes.c.ffprobe_cache)
                                              .where(episodes.c.series_id == 1)).all()
                for result in results:
                    subs = ast.literal_eval(result.subtitles)
                    assert any(x[0]=='en' and x[1] is None for x in subs), subs
                    expected_pl = not (phase == 'quick_sidecar_removed' and result.id == 1)
                    assert any(x[0]=='pl' and x[1] for x in subs) == expected_pl, subs
                    assert result.ffprobe_cache
                assert len(results) == args.episodes
                if args.quick_check:
                    expected_probes = {'quick_hit': 0, 'quick_sidecar_removed': 0,
                                       'quick_replaced': 1}.get(phase, args.episodes)
                    assert len(samples.get('knowit_probe', [])) == expected_probes, (phase, samples)
                print(f'{phase}: {wall:.3f} ms, probes={len(samples.get("knowit_probe", []))}',
                      file=sys.stderr, flush=True)
                output.append(dict(phase=phase, wall_ms=round(wall,3),
                                   stages={k:stats(v) for k,v in sorted(samples.items())}))
        db.database.remove()
        db.engine.dispose()
        print(json.dumps(dict(mode=args.mode, episodes=args.episodes,
                              library_size=args.library_size, results=output)), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--episodes', type=int, default=12)
    parser.add_argument('--library-size', type=int, default=12000)
    parser.add_argument('--mode', choices=['indexed', 'unindexed'], required=True)
    parser.add_argument('--quick-check', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.episodes <= min(args.library_size, 100) or args.library_size > 100000:
        parser.error('invalid synthetic fixture size')
    child(args)


if __name__ == '__main__':
    main()
