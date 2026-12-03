"""Optional, bounded AniList airing-schedule corroboration.

Public read-only GraphQL query, no account, bulk indexing or disk cache.
Only a narrowly selected season can request it; local crosswalks remain first.
An AniList date is supplementary evidence, not independent MAL numbering.
"""
from collections import OrderedDict
from datetime import datetime, timezone, date
import json
import threading
import time

import requests

from .resolver import MAX_ID, MAX_NUMBER, _object, _reject_constant


_ENDPOINT = "https://graphql.anilist.co"
_QUERY = """query ($id:Int!) {
  Media(id:$id,type:ANIME) {
    id idMal format status episodes
    airingSchedule(page:1,perPage:50) {
      pageInfo { hasNextPage }
      nodes { mediaId episode airingAt }
    }
  }
}"""
MAX_SCHEDULE = 50
MAX_BYTES = 128 * 1024
CACHE_TTL = 600
CACHE_SIZE = 64
MIN_INTERVAL = 3


def _positive(value, maximum):
    return type(value) is int and 0 < value <= maximum


def _parse(raw, al_id):
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                      parse_constant=_reject_constant)
    if not isinstance(data, dict) or data.get("errors"):
        raise ValueError("Invalid AniList response")
    media = data["data"]["Media"]
    if (not _positive(media["id"], MAX_ID) or media["id"] != al_id
            or not _positive(media["idMal"], MAX_ID)
            or media["format"] != "TV" or media["status"] not in ("RELEASING", "FINISHED")):
        raise ValueError("Unexpected AniList identity or format")
    count = media["episodes"]
    if count is not None and not _positive(count, MAX_NUMBER):
        raise ValueError("Invalid AniList episode count")
    schedule = media["airingSchedule"]
    nodes = schedule["nodes"]
    if (schedule["pageInfo"]["hasNextPage"] is not False
            or not isinstance(nodes, list) or not 1 <= len(nodes) <= MAX_SCHEDULE
            or (count is not None and len(nodes) > count)):
        raise ValueError("Incomplete AniList schedule")
    rows = {}
    dates = set()
    for node in nodes:
        ep, stamp = node["episode"], node["airingAt"]
        if (not _positive(node["mediaId"], MAX_ID) or node["mediaId"] != al_id
                or not _positive(ep, MAX_SCHEDULE) or ep in rows
                or not _positive(stamp, 4102444800)):
            raise ValueError("Invalid AniList airing row")
        day = datetime.fromtimestamp(stamp, timezone.utc).date()
        if day in dates:
            raise ValueError("Ambiguous same-day airing")
        dates.add(day)
        rows[ep] = (stamp, day)
    if sorted(rows) != list(range(1, len(rows) + 1)):
        raise ValueError("Noncontiguous AniList schedule")
    return media["idMal"], tuple(rows[i] for i in range(1, len(rows) + 1))


class AniListScheduleClient:
    def __init__(self, *, session=None, clock=time.time, monotonic=time.monotonic):
        self._session = session if session is not None else requests.Session()
        if session is None:
            self._session.trust_env = False
        self._clock = clock
        self._monotonic = monotonic
        self._cache = OrderedDict()
        self._lock = threading.Lock()
        self._next_request = 0

    def _get(self, al_id):
        with self._lock:
            now = self._monotonic()
            cached = self._cache.get(al_id)
            if cached is not None:
                stamp, evidence = cached
                if 0 <= now - stamp < CACHE_TTL:
                    self._cache.move_to_end(al_id)
                    return evidence
                del self._cache[al_id]
            # Do not delay a provider search behind an unbounded queue of
            # external requests; a later search can retry after the cooldown.
            if now < self._next_request:
                return None
            self._next_request = now + MIN_INTERVAL
            try:
                with self._session.post(
                    _ENDPOINT, json={"query": _QUERY, "variables": {"id": al_id}},
                    timeout=(3, 8), stream=True, allow_redirects=False,
                ) as response:
                    if response.status_code == 429:
                        retry = response.headers.get("Retry-After", "")
                        seconds = int(retry) if retry.isdecimal() and len(retry) <= 9 else 60
                        self._next_request = self._monotonic() + max(seconds, 60)
                        return None
                    if response.status_code != 200:
                        return None
                    raw = bytearray()
                    for chunk in response.iter_content(chunk_size=16384):
                        raw.extend(chunk)
                        if len(raw) > MAX_BYTES or self._monotonic() - now > 15:
                            return None
                    evidence = _parse(bytes(raw), al_id)
            except (requests.RequestException, ValueError, TypeError, KeyError, OverflowError, OSError):
                return None
            self._cache[al_id] = (self._monotonic(), evidence)
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
            return evidence

    def matches(self, al_id, mal_id, dates):
        """Require one contiguous owner date prefix, exact identity and aired rows."""
        if (not _positive(al_id, MAX_ID) or not _positive(mal_id, MAX_ID)
                or not isinstance(dates, tuple) or not 1 <= len(dates) <= MAX_SCHEDULE
                or any(type(day) is not date for day in dates)
                or len(set(dates)) != len(dates)):
            return False
        evidence = self._get(al_id)
        if evidence is None:
            return False
        actual_mal, rows = evidence
        if actual_mal != mal_id or len(rows) < len(dates):
            return False
        now = self._clock()
        return all(stamp <= now and actual == expected
                   for (stamp, actual), expected in zip(rows, dates))
