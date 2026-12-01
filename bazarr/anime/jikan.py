"""Bounded Jikan v4 episode-list reader with a reusable disk cache.

The base URL is trusted application configuration, never provider input.
Freshness here measures retrieval from that endpoint, not MAL upstream age.
Only complete, structurally valid lists are cached; failures never become
empty lists, and expired evidence is never returned after a failed refresh.
"""
from dataclasses import dataclass
from datetime import date
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time
from urllib.parse import urlsplit

import requests

from .corroboration import MalEpisode, MalEpisodeList
from .resolver import MAX_ID, MAX_NUMBER, _object, _reject_constant


MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_CACHE_BYTES = 4 * 1024 * 1024
MAX_PAGES = 20
MAX_EPISODES = 2000
CACHE_VERSION = 1
POSITIVE_TTL = 24 * 3600
EMPTY_TTL = 1800


class JikanError(RuntimeError):
    """Metadata unavailable, malformed, or outside the fetch budget."""


@dataclass(frozen=True, slots=True)
class EpisodeListResult:
    evidence: MalEpisodeList
    fetched_at: float
    cache_hit: bool


def _decode(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                      parse_constant=_reject_constant)


def _positive(value, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError("Invalid Jikan integer")
    return value


def _base_url(value):
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError("Invalid Jikan base URL")
    url = urlsplit(value)
    if (url.scheme not in ("http", "https") or not url.hostname
            or url.username is not None or url.password is not None
            or url.query or url.fragment or "\\" in value
            or any(p in (".", "..") for p in url.path.split("/"))
            or "%" in url.netloc or "%" in url.path):
        raise ValueError("Invalid Jikan base URL")
    # Accessing port also rejects malformed or out-of-range ports.
    _ = url.port
    return value.rstrip("/")


def _date(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) < 10:
        raise ValueError("Invalid Jikan air date")
    from datetime import datetime
    if len(value) == 10:
        return date.fromisoformat(value)
    return datetime.fromisoformat(value.replace("Z", "+00:00")).date()


def _episode(row, *, cached=False):
    if not isinstance(row, dict):
        raise ValueError("Invalid Jikan episode row")
    number = _positive(row.get("number" if cached else "mal_id"), MAX_NUMBER)
    titles = row.get("titles") if cached else [
        row.get(key) for key in ("title", "title_japanese", "title_romanji")
    ]
    if not isinstance(titles, list) or len(titles) > 3:
        raise ValueError("Invalid Jikan titles")
    if any(v is not None and (not isinstance(v, str) or len(v) > 2048) for v in titles):
        raise ValueError("Invalid Jikan title")
    return MalEpisode(number, tuple(v for v in titles if v), _date(row.get("aired")))


def _ordered(rows):
    if len(rows) > MAX_EPISODES or any(a.number >= b.number for a, b in zip(rows, rows[1:])):
        raise ValueError("Unordered, duplicate or oversized Jikan episode list")
    return tuple(rows)


class JikanEpisodeClient:
    """One instance per configured endpoint; reuse it for batched lookups.

    Sequential fetches are rate-spaced within this instance. Atomic replacement
    protects cache readers even across processes; cross-process request
    deduplication and a global scheduler are deliberately not implemented.
    """

    def __init__(self, base_url, cache_dir, *, session=None, clock=time.time,
                 monotonic=time.monotonic, sleep=time.sleep):
        self.base_url = _base_url(base_url)
        self.source = hashlib.sha256(self.base_url.encode("utf-8")).hexdigest()
        self.cache_dir = Path(cache_dir) / ("jikan-v1-" + self.source)
        self._session = session if session is not None else requests.Session()
        if session is None:
            self._session.trust_env = False
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._last_request = None
        self._lock = threading.Lock()

    def _path(self, mal_id):
        return self.cache_dir / f"{mal_id}.json"

    def _read(self, mal_id):
        try:
            with self._path(mal_id).open("rb") as stream:
                raw = stream.read(MAX_CACHE_BYTES + 1)
            if len(raw) > MAX_CACHE_BYTES:
                return None
            data = _decode(raw)
            if (not isinstance(data, dict) or type(data.get("version")) is not int
                    or data["version"] != CACHE_VERSION or data.get("source") != self.source
                    or type(data.get("mal_id")) is not int or data["mal_id"] != mal_id
                    or data.get("complete") is not True):
                return None
            stamp = data.get("fetched_at")
            if type(stamp) not in (int, float) or not math.isfinite(stamp):
                return None
            rows = data.get("episodes")
            if not isinstance(rows, list) or len(rows) > MAX_EPISODES:
                return None
            age = self._clock() - stamp
            if not 0 <= age < (POSITIVE_TTL if rows else EMPTY_TTL):
                return None
            episodes = _ordered([_episode(row, cached=True) for row in rows])
            return EpisodeListResult(MalEpisodeList(mal_id, episodes, True), stamp, True)
        except (OSError, ValueError, TypeError, RecursionError, OverflowError):
            return None

    def _write(self, evidence, stamp):
        data = {"version": CACHE_VERSION, "source": self.source,
                "mal_id": evidence.mal_id, "complete": True, "fetched_at": stamp,
                "episodes": [{"number": row.number, "titles": list(row.titles),
                              "aired": row.air_date.isoformat() if row.air_date else None}
                             for row in evidence.episodes]}
        raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(raw) > MAX_CACHE_BYTES:
            raise JikanError("Jikan cache size exceeded")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.cache_dir, prefix=".episode-",
                                             suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._path(evidence.mal_id))
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _page(self, mal_id, page, deadline):
        if self._last_request is not None:
            pause = 0.5 - (self._monotonic() - self._last_request)
            if pause > 0:
                self._sleep(pause)
        remaining = deadline - self._monotonic()
        if remaining <= 0:
            raise JikanError("Jikan fetch deadline exceeded")
        self._last_request = self._monotonic()
        with self._session.get(f"{self.base_url}/v4/anime/{mal_id}/episodes",
                               params={"page": page}, headers={"Accept": "application/json"},
                               timeout=(min(5, remaining), min(10, remaining)),
                               allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                raise JikanError(f"Jikan HTTP {response.status_code}")
            raw = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                if self._monotonic() >= deadline:
                    raise JikanError("Jikan fetch deadline exceeded")
                if len(raw) + len(chunk) > MAX_PAGE_BYTES:
                    raise JikanError("Jikan page size exceeded")
                raw.extend(chunk)
        return _decode(bytes(raw))

    def _fetch(self, mal_id):
        deadline = self._monotonic() + 45
        rows = []
        last_page = None
        for page in range(1, MAX_PAGES + 1):
            data = self._page(mal_id, page, deadline)
            if not isinstance(data, dict) or not isinstance(data.get("pagination"), dict):
                raise ValueError("Invalid Jikan response")
            paging = data["pagination"]
            last = _positive(paging.get("last_visible_page"), MAX_PAGES)
            next_page = paging.get("has_next_page")
            if (type(next_page) is not bool or page > last or next_page != (page < last)
                    or (last_page is not None and last != last_page)):
                raise ValueError("Inconsistent Jikan pagination")
            last_page = last
            items = data.get("data")
            if (not isinstance(items, list) or len(rows) + len(items) > MAX_EPISODES
                    or (not items and (page != 1 or next_page))):
                raise ValueError("Invalid Jikan page data")
            rows.extend(_episode(row) for row in items)
            if not next_page:
                return MalEpisodeList(mal_id, _ordered(rows), True)
        raise JikanError("Jikan page budget exceeded")

    def get(self, mal_id):
        _positive(mal_id, MAX_ID)
        with self._lock:
            cached = self._read(mal_id)
            if cached is not None:
                return cached
            try:
                evidence = self._fetch(mal_id)
                stamp = self._clock()
                self._write(evidence, stamp)
                return EpisodeListResult(evidence, stamp, False)
            except JikanError:
                raise
            except (requests.RequestException, OSError, ValueError, TypeError,
                    RecursionError, OverflowError) as exc:
                # Do not log a URL, response body or transport credentials.
                raise JikanError("Jikan episode metadata unavailable or invalid") from exc
