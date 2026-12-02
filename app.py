"""Web API for the watchlist checker (FastAPI).

Run locally with:  python -m uvicorn app:app --reload
Then open http://127.0.0.1:8000 for the web page (API docs at /docs).

API keys come only from environment variables (a local .env file is loaded
into the environment by config.py). TMDB is the default backend; SerpApi is
only available when ENABLE_SERPAPI=1, so public visitors can't use up its quota.

Optional environment variables:
  UPSTASH_REDIS_REST_URL / UPSTASH_REDIS_REST_TOKEN  keep the cache in Upstash
      Redis, so it survives restarts (otherwise it's a local file)
  CHECK_TIME_LIMIT      seconds a check may spend on lookups (default 60)
  RATE_LIMIT            checks per IP per 10 minutes (default 12)
"""

import logging
import mimetypes
import os
import re
import threading
import time
from collections import defaultdict, deque
from functools import lru_cache
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles

import checker
import config
import serpapi_backend
import tmdb_backend
from scraper import UserNotFound, WatchlistError, fetch_watchlist
from services import CANONICAL_SERVICES, check_my_services, normalise_region, split_title
from storage import Cache, FileStore, UpstashStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("watchlist")

# Letterboxd usernames are letters, numbers and underscores. Checking this also
# stops a crafted "username" from reaching other pages on letterboxd.com.
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,40}$")


class Backend(NamedTuple):
    lookup: Callable
    key_env: str      # environment variable holding the API key
    delay: float      # seconds each worker waits after a lookup
    workers: int      # concurrent lookups


BACKENDS = {
    "tmdb": Backend(tmdb_backend.lookup_details, "TMDB_API_KEY", 0.0, 8),
    "serpapi": Backend(serpapi_backend.lookup, "SERPAPI_KEY", 0.5, 2),
}
DEFAULT_BACKEND = "tmdb"

CHECK_TIME_LIMIT = float(os.environ.get("CHECK_TIME_LIMIT", "60"))  # seconds of lookups per check
MAX_WATCHLIST_PAGES = 40           # ~1,100 films; bigger watchlists are cut off (and say so)
MAX_CONCURRENT_CHECKS = 3          # the free instance is small: refuse more than this at once
RATE_LIMIT = int(os.environ.get("RATE_LIMIT", "12"))
RATE_WINDOW = 600                  # seconds


class RateLimiter:
    """Allows `limit` hits per key in any `window` seconds (sliding window, in memory)."""

    def __init__(self, limit, window, clock=time.monotonic):
        self.limit = limit
        self.window = window
        self.clock = clock
        self.hits = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key):
        """Record a hit for `key`. Returns 0 if allowed, else seconds until it would be."""
        now = self.clock()
        with self._lock:
            hits = self.hits[key]
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(1, int(self.window - (now - hits[0])) + 1)
            hits.append(now)
            if len(self.hits) > 10_000:  # forget idle visitors so memory stays bounded
                for k in [k for k, v in self.hits.items() if not v or now - v[-1] >= self.window]:
                    del self.hits[k]
            return 0


check_limiter = RateLimiter(RATE_LIMIT, RATE_WINDOW)
check_slots = threading.BoundedSemaphore(MAX_CONCURRENT_CHECKS)


def client_ip(request):
    """The visitor's IP. Render sits behind a proxy, so use the forwarded headers."""
    for header in ("cf-connecting-ip", "true-client-ip"):
        if request.headers.get(header):
            return request.headers[header].strip()
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"

app = FastAPI(
    title="Letterboxd Watchlist Finder",
    description="Which films on a public Letterboxd watchlist are on your streaming services?",
)


@lru_cache(maxsize=1)
def get_cache():
    """One shared cache for all requests (thread-safe; see storage.Cache)."""
    url, token = os.environ.get("UPSTASH_REDIS_REST_URL"), os.environ.get("UPSTASH_REDIS_REST_TOKEN")
    store = UpstashStore(url, token) if url and token else FileStore(config.CACHE_FILE)
    log.info("Cache store: %s", type(store).__name__)
    return Cache(None, config.CACHE_DAYS, prune_days=config.CACHE_PRUNE_DAYS, store=store)


def serpapi_enabled():
    return os.environ.get("ENABLE_SERPAPI") == "1"


def _bad_request(message):
    return HTTPException(status_code=422, detail=message)


def parse_services(raw):
    """'Netflix, Disney Plus' -> ['Netflix', 'Disney Plus']. Empty means every
    known service. Raises a 422 for names that aren't canonical."""
    names = [name.strip() for name in (raw or "").split(",") if name.strip()]
    if not names:
        return list(CANONICAL_SERVICES)
    problems = check_my_services(names)
    if problems:
        hints = [f"'{name}' (did you mean '{fix}'?)" if fix else f"'{name}'" for name, fix in problems]
        raise _bad_request(f"Unknown service(s): {', '.join(hints)}. See /api/services.")
    return list(dict.fromkeys(names))


def _match(title, services, wanted, details, letterboxd_url):
    name, year = split_title(title)
    return {
        "title": name,
        "year": int(year) if year else None,
        "services": [s for s in services if s in wanted],
        "poster_url": tmdb_backend.poster_url(details.get("poster_path")),
        "letterboxd_url": letterboxd_url,
    }


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/services")
def list_services():
    """Canonical service names accepted by /api/check."""
    return {"services": list(CANONICAL_SERVICES)}


@app.get("/api/check")
def check(
    request: Request,
    username: str = Query(..., description="Letterboxd username (watchlist must be public)"),
    region: str = Query("GB", description="Two-letter country code"),
    services: Optional[str] = Query(None, description="Comma-separated canonical names; empty means all"),
    refresh: bool = Query(False, description="Ignore cached results"),
    backend: str = Query(DEFAULT_BACKEND, description="'tmdb', or 'serpapi' if enabled on the server"),
    cache: Cache = Depends(get_cache),
):
    """Which films on `username`'s watchlist are on the given services."""
    username = username.strip()
    if not USERNAME_PATTERN.fullmatch(username):
        raise _bad_request("username may only contain letters, numbers and underscores")
    try:
        region = normalise_region(region)
    except ValueError as e:
        raise _bad_request(str(e)) from e
    wanted = parse_services(services)
    if backend not in BACKENDS or (backend == "serpapi" and not serpapi_enabled()):
        allowed = ["tmdb", "serpapi"] if serpapi_enabled() else ["tmdb"]
        raise _bad_request(f"backend must be one of: {', '.join(allowed)}")

    chosen = BACKENDS[backend]
    api_key = os.environ.get(chosen.key_env)
    if not api_key:
        raise HTTPException(status_code=503, detail=f"{chosen.key_env} is not set on the server")

    # Only valid requests count towards the limit, so a typo doesn't use one up.
    ip = client_ip(request)
    wait = check_limiter.check(ip)
    if wait:
        log.info("Rate limited %s (retry in %ss)", ip, wait)
        raise HTTPException(
            status_code=429, headers={"Retry-After": str(wait)},
            detail=f"Too many checks from your connection. Try again in {max(1, round(wait / 60))} min.",
        )
    if not check_slots.acquire(blocking=False):
        log.info("Busy: refused a check (%d already running)", MAX_CONCURRENT_CHECKS)
        raise HTTPException(status_code=503, headers={"Retry-After": "30"},
                            detail="The server is busy with other checks. Try again in a moment.")
    try:
        return _run_check(username, region, wanted, backend, chosen, api_key, refresh, cache)
    finally:
        check_slots.release()


def _run_check(username, region, wanted, backend, chosen, api_key, refresh, cache):
    started = time.monotonic()
    try:
        watchlist = fetch_watchlist(username, max_pages=MAX_WATCHLIST_PAGES)
    except UserNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except WatchlistError as e:
        log.warning("Watchlist fetch failed for %s: %s", username, e)
        raise HTTPException(status_code=502, detail=f"Couldn't read the watchlist: {e}") from e
    fetched = time.monotonic()

    def on_failed(title, error):
        log.warning("Lookup failed (%s, %s): %s: %s", backend, region, title, error)

    try:
        result = checker.check_films(
            list(watchlist), chosen.lookup, api_key, backend, region, cache,
            refresh=refresh, delay=chosen.delay, max_workers=chosen.workers,
            on_failed=on_failed, time_limit=CHECK_TIME_LIMIT,
        )
    finally:
        cache.save()

    truncated = getattr(watchlist, "truncated", False)
    log.info(
        "Checked %s (%s): %d films%s, %d from cache, %d lookups, %d failed, %.1fs watchlist + %.1fs lookups%s",
        username, region, len(watchlist), " (truncated)" if truncated else "",
        len(result.results) - result.succeeded, result.api_calls, len(result.failed),
        fetched - started, time.monotonic() - fetched,
        f"; stopped: {result.stop_reason}" if result.stop_reason else "",
    )

    # Nothing to show because the backend failed: report that as an error.
    # (With some results, e.g. from the cache, return them plus stopped_reason.)
    if not result.results and result.stop_reason:
        raise HTTPException(status_code=503, detail=result.stop_reason)
    if not result.results and result.api_calls > 0:
        raise HTTPException(status_code=502, detail=f"Couldn't reach the {backend} backend")

    wanted_set = set(wanted)
    matches = [
        _match(title, found, wanted_set, result.details.get(title, {}), watchlist.get(title))
        for title, found in result.results.items()
        if wanted_set.intersection(found)
    ]
    return {
        "username": username,
        "region": region,
        "total_films": len(watchlist),
        "checked": len(result.results),
        "failed": result.failed,
        "matches": matches,
        "api_calls": result.api_calls,
        "stopped_reason": result.stop_reason,
        "truncated": truncated,
    }


# The frontend (web/) is served from "/". Mounted last so the /api routes above
# take precedence; html=True serves index.html for "/".
WEB_DIR = Path(__file__).resolve().parent / "web"
mimetypes.add_type("application/manifest+json", ".webmanifest")  # not in Python's default table
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
