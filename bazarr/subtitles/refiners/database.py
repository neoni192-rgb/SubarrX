# coding=utf-8
# fmt: off

import ast
import re

from subliminal import Episode, Movie

from utilities.path_mappings import path_mappings
from app.database import TableShows, TableEpisodes, TableMovies, TableArrInstances, database, select

from .utils import convert_to_guessit


_TITLE_RE = re.compile(r'\s(\(\d{4}\))')


def _stored_episode_release_group(rows):
    """Only reuse the same file's metadata when the existing path is unambiguous."""
    if not rows:
        return None
    first = rows[0]
    group = first.release_group
    if not isinstance(group, str) or not group or not first.episode_file_id:
        return None
    owner = (first.arr_instance_id, first.series_id, first.sonarrSeriesId, first.episode_file_id)
    if any((row.arr_instance_id, row.series_id, row.sonarrSeriesId, row.episode_file_id) != owner
           or not isinstance(row.release_group, str) or row.release_group.casefold() != group.casefold()
           for row in rows):
        return None
    return group


def refine_from_db(path, video):
    if isinstance(video, Episode):
        # Do not infer the scoring owner from the global reverse mapping.
        owner = getattr(video, '_ansi2_arr_owner', None)
        has_owner = type(owner) is int and owner > 0
        video._ansi2_arr_release_group = None
        if has_owner:
            enabled = database.execute(select(TableArrInstances.id).where(
                TableArrInstances.id == owner, TableArrInstances.kind == 'sonarr',
                TableArrInstances.enabled == 1)).scalar_one_or_none()
            if enabled is None:
                return video
            remote_path = path_mappings.path_replace_reverse_instance(path, owner, 'episode')
            if path_mappings.path_replace_instance(remote_path, owner, 'episode') != path:
                return video
        else:
            remote_path = path_mappings.path_replace_reverse(path)
        stmt = (
            select(TableShows.title.label('seriesTitle'),
                   TableEpisodes.season,
                   TableEpisodes.episode,
                   TableEpisodes.title.label('episodeTitle'),
                   TableShows.year,
                   TableShows.tvdbId,
                   TableShows.alternativeTitles,
                   TableEpisodes.format,
                   TableEpisodes.resolution,
                   TableEpisodes.video_codec,
                   TableEpisodes.audio_codec,
                   TableEpisodes.path,
                   TableShows.imdbId,
                   TableEpisodes.sonarrSeriesId,
                   TableEpisodes.sonarrEpisodeId,
                   TableEpisodes.arr_instance_id,
                   TableEpisodes.absoluteEpisode,
                   TableEpisodes.series_id,
                   TableEpisodes.episode_file_id,
                   TableEpisodes.release_group)
            .select_from(TableEpisodes)
            .join(TableShows)
            .where(TableEpisodes.path == remote_path))
        if has_owner:
            stmt = stmt.where(TableEpisodes.arr_instance_id == owner,
                              TableShows.arr_instance_id == owner,
                              TableShows.sonarrSeriesId == TableEpisodes.sonarrSeriesId)
        rows = database.execute(stmt).all()
        data = rows[0] if rows else None
        if has_owner:
            video._ansi2_arr_release_group = _stored_episode_release_group(rows)

        if data:
            video.series = _TITLE_RE.sub('', data.seriesTitle)
            video.season = int(data.season)
            video.episode = int(data.episode)
            video.absolute_episode = int(data.absoluteEpisode) if data.absoluteEpisode else None
            video.title = data.episodeTitle

            # Only refine year as a fallback
            if not video.year and data.year:
                if int(data.year) > 0:
                    video.year = int(data.year)

            video.series_tvdb_id = int(data.tvdbId)
            video.alternative_series = ast.literal_eval(data.alternativeTitles)
            if data.imdbId and not video.series_imdb_id:
                video.series_imdb_id = data.imdbId
            if not video.source:
                video.source = convert_to_guessit('source', str(data.format))
            if not video.resolution:
                video.resolution = str(data.resolution)
            if not video.video_codec:
                if data.video_codec:
                    video.video_codec = convert_to_guessit('video_codec', data.video_codec)
            if not video.audio_codec:
                if data.audio_codec:
                    video.audio_codec = convert_to_guessit('audio_codec', data.audio_codec)

            video.sonarrSeriesId = data.sonarrSeriesId
            video.sonarrEpisodeId = data.sonarrEpisodeId
            # Carry the owning instance so per-instance refiners (arr history)
            # hit the right Sonarr; None on a pre-backfill/default install.
            video.arr_instance_id = data.arr_instance_id
    elif isinstance(video, Movie):
        data = database.execute(
            select(TableMovies.title,
                   TableMovies.year,
                   TableMovies.alternativeTitles,
                   TableMovies.format,
                   TableMovies.resolution,
                   TableMovies.video_codec,
                   TableMovies.audio_codec,
                   TableMovies.imdbId,
                   TableMovies.tmdbId,
                   TableMovies.arr_instance_id,
                   TableMovies.radarrId)
            .where(TableMovies.path == path_mappings.path_replace_reverse_movie(path))) \
            .first()

        if data:
            video.title = _TITLE_RE.sub('', data.title)

            # Only refine year as a fallback
            if not video.year and data.year:
                if int(data.year) > 0:
                    video.year = int(data.year)

            if data.imdbId and not video.imdb_id:
                video.imdb_id = data.imdbId
            if data.tmdbId and not video.tmdb_id:
                video.tmdb_id = data.tmdbId
 
            video.alternative_titles = ast.literal_eval(data.alternativeTitles)
            if not video.source:
                if data.format:
                    video.source = convert_to_guessit('source', data.format)
            if not video.resolution:
                if data.resolution:
                    video.resolution = data.resolution
            if not video.video_codec:
                if data.video_codec:
                    video.video_codec = convert_to_guessit('video_codec', data.video_codec)
            if not video.audio_codec:
                if data.audio_codec:
                    video.audio_codec = convert_to_guessit('audio_codec', data.audio_codec)

            video.radarrId = data.radarrId
            video.arr_instance_id = data.arr_instance_id

    return video
