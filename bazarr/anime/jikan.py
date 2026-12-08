"""Bounded Jikan v4 episode-list reader with a reusable disk cache.

The base URL is trusted application configuration, never provider input.
Freshness here measures retrieval from that endpoint, not MAL upstream age.
Only complete, structurally valid lists are cached; failures never become
empty lists, and expired evidence is never returned after a failed refresh.
"""
from dataclasses import dataclass
from datetime import date
from email.utils import parsedate_to_datetime
import hashlib
import json
import logging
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
from .season import MalSeason, SeasonMatch, discover_season_ids, resolve_season


MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_CACHE_BYTES = 4 * 1024 * 1024
MAX_PAGES = 20
MAX_EPISODES = 2000
CACHE_VERSION = 1
POSITIVE_TTL = 24 * 3600
EMPTY_TTL = 1800
TENRAI_API_ROOT = "https://api.tenrai.org/v1"
PUBLIC_HOSTS = ("api.tenrai.org", "api.jikan.moe")
logger = logging.getLogger(__name__)


class JikanError(RuntimeError):
    """Metadata unavailable, malformed, or outside the fetch budget."""


class JikanUnavailable(JikanError):
    """An independently configured backup may be tried; no evidence was accepted."""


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


def _endpoint(value):
    """Keep local Jikan v4 and public Tenrai v1 roots distinct."""
    base = _base_url(value)
    url = urlsplit(base)
    if url.hostname in PUBLIC_HOSTS:
        version = "/v1" if url.hostname == "api.tenrai.org" else "/v4"
        if url.scheme != "https" or url.port not in (None, 443) or url.path not in ("", version):
            raise ValueError("Invalid public MAL API root")
        # A legacy public Jikan configuration must never call the retired host.
        return TENRAI_API_ROOT, TENRAI_API_ROOT, "tenrai"
    if base.endswith("/v4"):
        base = base[:-3]
    return base, base + "/v4", "jikan"


def _retry_after(value, now):
    """Accept seconds or an HTTP-date; invalid/missing headers cool down for a minute."""
    try:
        try:
            delay = float(value)
        except (ValueError, TypeError):
            delay = parsedate_to_datetime(value).timestamp() - now
        if not math.isfinite(delay):
            raise ValueError("Non-finite delay")
        return max(1.0, delay)
    except (ValueError, TypeError, OverflowError, AttributeError):
        return 60.0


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
        self.base_url, self.api_root, self.backend = _endpoint(base_url)
        self.source = hashlib.sha256(self.base_url.encode("utf-8")).hexdigest()
        self.cache_dir = Path(cache_dir) / ("jikan-v1-" + self.source)
        self._session = session if session is not None else requests.Session()
        if session is None:
            self._session.trust_env = False
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._last_request = None
        self._cooldown_until = 0.0
        self._request_spacing = 1.5 if self.backend == "tenrai" else 0.5
        self._lock = threading.Lock()
        self._season_cache = {}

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
        return self._request(f"anime/{mal_id}/episodes", {"page": page}, deadline)

    def _request(self, path, params, deadline):
        now = self._monotonic()
        if now < self._cooldown_until:
            raise JikanUnavailable("MAL endpoint cooling down")
        if self._last_request is not None:
            pause = self._request_spacing - (now - self._last_request)
            if pause > 0:
                if now + pause >= deadline:
                    raise JikanUnavailable("MAL fetch deadline exceeded")
                self._sleep(pause)
        remaining = deadline - self._monotonic()
        if remaining <= 0:
            raise JikanUnavailable("MAL fetch deadline exceeded")
        self._last_request = self._monotonic()
        with self._session.get(f"{self.api_root}/{path}",
                               params=params, headers={"Accept": "application/json"},
                               timeout=(min(5, remaining), min(10, remaining)),
                               allow_redirects=False, stream=True) as response:
            status = response.status_code
            if status == 429:
                delay = _retry_after(response.headers.get("Retry-After"), self._clock())
                self._cooldown_until = self._monotonic() + delay
                raise JikanUnavailable("MAL HTTP 429")
            if status in (404, 408) or 500 <= status <= 599:
                raise JikanUnavailable(f"MAL HTTP {status}")
            if status != 200:
                raise JikanError(f"MAL HTTP {status}")
            raw = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                if self._monotonic() >= deadline:
                    raise JikanUnavailable("MAL fetch deadline exceeded")
                if len(raw) + len(chunk) > MAX_PAGE_BYTES:
                    raise JikanError("Jikan page size exceeded")
                raw.extend(chunk)
        return _decode(bytes(raw))

    def _fetch(self, mal_id, deadline):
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
            # Reject malformed ordering before another request can trigger fallback.
            _ordered(rows)
            if not next_page:
                return MalEpisodeList(mal_id, _ordered(rows), True)
        raise JikanError("Jikan page budget exceeded")

    def get(self, mal_id, *, deadline=None):
        _positive(mal_id, MAX_ID)
        with self._lock:
            cached = self._read(mal_id)
            if cached is not None:
                return cached
            try:
                budget = self._monotonic() + 45 if deadline is None else deadline
                evidence = self._fetch(mal_id, budget)
                stamp = self._clock()
                self._write(evidence, stamp)
                return EpisodeListResult(evidence, stamp, False)
            except JikanError:
                raise
            except requests.RequestException as exc:
                raise JikanUnavailable("MAL episode transport unavailable") from exc
            except (OSError, ValueError, TypeError, RecursionError, OverflowError) as exc:
                # Do not log a URL, response body or transport credentials.
                raise JikanError("Jikan episode metadata unavailable or invalid") from exc


    def get_season(self, mal_id, *, deadline=None):
        """Fetch compact entry metadata by ID only; bounded in-memory TTL cache."""
        _positive(mal_id, MAX_ID)
        with self._lock:
            now = self._clock()
            cached = self._season_cache.get(mal_id)
            if cached is not None and 0 <= now - cached[0] < POSITIVE_TTL:
                return cached[1]
            try:
                budget = self._monotonic() + 15 if deadline is None else deadline
                payload = self._request(f"anime/{mal_id}/full", None, budget)
                entry = _season_entry(payload, mal_id)
            except JikanError:
                raise
            except requests.RequestException as exc:
                raise JikanUnavailable("MAL season transport unavailable") from exc
            except (OSError, ValueError, TypeError, RecursionError, OverflowError) as exc:
                raise JikanError("Jikan season metadata unavailable or invalid") from exc
            if len(self._season_cache) >= 512:
                self._season_cache.pop(next(iter(self._season_cache)))
            self._season_cache[mal_id] = (self._clock(), entry)
            return entry


class MalFallbackClient:
    """Fail over one whole read, never combine pages or cache evidence across sources."""

    def __init__(self, primary, backup, *, monotonic=time.monotonic):
        self.primary = primary
        self.backup = backup
        self._monotonic = monotonic

    def _read(self, method, mal_id, primary_budget, total_budget):
        start = self._monotonic()
        try:
            result = getattr(self.primary, method)(mal_id, deadline=start + primary_budget)
            logger.debug("MAL metadata read via %s", self.primary.backend)
            return result
        except JikanUnavailable:
            if self._monotonic() >= start + total_budget:
                raise
            logger.debug("MAL metadata unavailable via %s; trying %s",
                         self.primary.backend, self.backup.backend)
            return getattr(self.backup, method)(mal_id, deadline=start + total_budget)

    def get(self, mal_id):
        return self._read("get", mal_id, 30, 45)

    def get_season(self, mal_id):
        return self._read("get_season", mal_id, 8, 15)


def configured_mal_client(endpoint, cache_dir, mode=None):
    """Explicit host opt-in; retain legacy local selection and disabled behavior."""
    if mode is None:
        return JikanEpisodeClient(endpoint, cache_dir) if endpoint else None
    if mode == "TENRAI_ONLY":
        return JikanEpisodeClient(TENRAI_API_ROOT, cache_dir)
    if mode not in ("AUTO", "LOCAL_FIRST", "LOCAL_JIKAN_ONLY") or not endpoint:
        raise ValueError("Invalid MAL mode or missing Jikan endpoint")
    local = JikanEpisodeClient(endpoint, cache_dir)
    if local.backend != "jikan":
        raise ValueError("Local Jikan endpoint required")
    if mode == "LOCAL_JIKAN_ONLY":
        return local
    tenrai = JikanEpisodeClient(TENRAI_API_ROOT, cache_dir)
    return MalFallbackClient(tenrai, local) if mode == "AUTO" else MalFallbackClient(local, tenrai)


def _season_entry(payload, mal_id):
    row = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(row, dict) or _positive(row.get("mal_id"), MAX_ID) != mal_id:
        raise ValueError("MAL identity mismatch")
    titles = row.get("titles")
    if not isinstance(titles, list) or not 1 <= len(titles) <= 64:
        raise ValueError("Invalid catalogue titles")
    names = []
    for item in titles:
        name = item.get("title") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name.strip() or len(name) > 2048:
            raise ValueError("Invalid catalogue title")
        names.append(name)
    year = row.get("year")
    if year is None:
        aired = row.get("aired")
        if isinstance(aired, dict) and aired.get("from"):
            year = _date(aired["from"]).year
    if year is not None and (type(year) is not int or not 1900 <= year <= 2200):
        raise ValueError("Invalid premiere year")
    count = row.get("episodes")
    if count is not None:
        _positive(count, MAX_NUMBER)
    kind = row.get("type")
    if not isinstance(kind, str) or not kind or len(kind) > 32:
        raise ValueError("Invalid catalogue type")
    relations = row.get("relations")
    if not isinstance(relations, list) or len(relations) > 128:
        raise ValueError("Invalid catalogue relations")
    sequels = []
    for relation in relations:
        if not isinstance(relation, dict):
            raise ValueError("Invalid catalogue relation")
        if relation.get("relation") != "Sequel":
            continue
        items = relation.get("entry")
        if not isinstance(items, list) or len(items) > 64:
            raise ValueError("Invalid sequel list")
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Invalid sequel")
            if item.get("type") == "anime":
                sequels.append(_positive(item.get("mal_id"), MAX_ID))
    return MalSeason(mal_id, tuple(names), year, count, kind, tuple(dict.fromkeys(sequels)))


def resolve_tvdb_season(series, season, local, bridge, animap, client):
    """Fast path: TVDB identity hints, compact MAL entries, season offsets.

    No episode-list fetch or textual search. Non-candidates are explicit
    escalation signals. Do not silently drop unavailable competing entries.
    """
    hints = discover_season_ids(series, season, bridge, animap)
    if not hints.mal_ids:
        return SeasonMatch("NOT_FOUND", "no_mal_identity_hint")
    if len(hints.mal_ids) > 8:
        return SeasonMatch("UNSUPPORTED", "season_metadata_budget")
    if local.regular_contiguous is not True:
        return SeasonMatch("UNSUPPORTED", "non_contiguous_or_special_season")
    try:
        entries = tuple(client.get_season(mid) for mid in hints.mal_ids)
    except JikanError:
        return SeasonMatch("UNAVAILABLE", "season_metadata_unavailable")
    return resolve_season(local, entries)
